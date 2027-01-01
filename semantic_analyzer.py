# my_compiler/semantic_analyzer.py
"""
المحلل الدلالي وفاحص الأنواع.

الفكرة العامة:
  * يمر على كل الجمل (بما فيها الشروط والحلقات والدوال والهياكل) ويستنتج نوع كل تعبير.
  * لا يتوقف عند أول خطأ: كل جملة تُفحص داخل try/except، وتُجمع الأخطاء كلها
    في self.errors (والتحذيرات في self.warnings) لعرضها معاً.
  * بعد خطأ في تعريف متغير يُعرَّف المتغير بنوع UNKNOWN كي لا تنهال أخطاء متتالية
    ناتجة عن الخطأ الأول.
  * الدوال تُفحص عند استدعائها (لأن الأنواع الفعلية للوسائط معروفة حينها)، تماماً
    كما يفعل مولّد الكود. أما الدوال التي لا تُستدعى أبداً فتُفحص بأنواعها المعلنة
    وتتحول أخطاؤها إلى تحذيرات لأنها لن تؤثر على تشغيل البرنامج.
"""

import copy
import functools
import re

from .ownership import Link as OriginLink
from .diagnostics import (
    CompilerError, PHASE_SEMANTIC, SEVERITY_WARNING, did_you_mean, suggest_similar, normalize_name,
    NAME_DISPLAY, related_position, lookup_id,
)
from .symbol_table import SymbolTable, Symbol
from .lang_types import (
    is_optional, optional, strip_optional, nullable_pointer, is_pointer_like,
    ARABIC_TYPES, UNKNOWN, CONTAINER_KINDS, is_dict_key,
    TYPE_SYNONYMS, type_to_arabic, is_numeric, is_aggregate_like, is_assignable,
    is_kind_spec, is_concrete, spec_matches, index_assign_is_array_form, type_to_source, is_pointer,
    is_function_type,
    EXTERN_TYPES, NUMERIC_TYPE_NAMES, REMOVED_TYPE_NAMES, is_sized, is_slice, value_type, C_STRING, is_integer, peer_type, widens,
    is_fallible, STANDARD_ERRORS, is_enum,
    is_type_param, unify_type_params, substitute_type_params,
)
from . import lang_types
from . import warning_policy
from .builtin_funcs import BUILTINS, resolve_builtin, is_range_call
from . import lowlevel              # noqa: F401  (يسجّل مدمجات الطبقة المنخفضة)
from . import std_intrinsics       # noqa: F401  (يسجّل الدوال الداخلية للمكتبة القياسية)
from .allocators import ALLOCATOR_CONSTANTS, is_default_allocator, require_allocator
from .ast_nodes import (ASTNode, TypeExpr, TypeArgNode, TupleNode, DestructureNode, GenericArgsNode,
                        TryNode, IfErrNode, ReadyNode, ZeroNode, ListPartNode,
)
from .ast_nodes import (
    NumberNode, FloatNode, StringNode, CharNode, BoolNode, NoneNode,
    VarNode, IndexNode, BinaryOpNode, UnaryOpNode, ArrayNode,
    ListNode, DictNode, AssignNode, ConstAssignNode, IndexAssignNode, AugAssignNode,
    BreakNode, ContinueNode, ForInNode, WhileNode, IfNode,
    CaseNode, SwitchNode, StructDefNode, StructInitNode, GetFieldNode, SetFieldNode,
    FuncDefNode, ReturnNode, FuncCallNode, ExternFuncNode, DeferNode, DefaultAllocatorNode, UnsafeBlockNode,
    NoDefaultNode,
    UncheckedNode, ErrorSetNode, ErrorValueNode, EnumDefNode, CallExprNode,
    TaggedUnionPatternNode, RefNode, ImportNode, DerefAssignNode, BindNode, IfNilNode,
)


# 0.20.0 (البند 5): المدمجات التي تعدّل وسيطها الأول في مكانه. تعديل معامل بها يحتاج «&» في التوقيع.
# ما يعمل على collections.Slots من كلمات القوائم، وما لا يعمل عليها ويُقال لماذا
SLOTS_WORDS, NOT_SLOTS_WORDS = ("append", "remove", "len", "contains"), ("sort", "sort_by", "swap", "insert", "reverse", "sorted", "reserve", "find")
IN_PLACE_BUILTINS = frozenset({"append", "reserve", "insert", "sort", "sort_by", "reverse", "remove", "free", "swap"})


def part_text(node):
    """q[a:b] كما كُتب (للرسائل)."""
    ends = [("" if x is None else str(x.value) if isinstance(x, NumberNode) else place_text(x) or "...") for x in (node.start, node.stop)]
    return f"{place_text(node.base) or 'q'}[{ends[0]}:{ends[1]}]"


@functools.lru_cache(None)
def builtin_list_params(name):
    """أرقام معاملات المدمجة التي نوعها list[T] في توقيعها (وcopy): تقبل جزءاً من قائمة."""
    if name == "copy":
        return frozenset({0})
    from .builtin_signatures import SIGNATURES, parse_signature
    return frozenset(i for form in SIGNATURES.get(name, ()) for i, p in enumerate(parse_signature(form)["params"]) if p["type"].startswith("list["))


def place_text(node):
    """المكان كما كُتب، للرسائل: q، q[0]، p.name."""
    if isinstance(node, str):
        return node
    if isinstance(node, VarNode):
        return node.name
    if isinstance(node, GetFieldNode):
        return place_text(node.obj_expr) + (f"[{node.field_name}]" if node.field_name.isdigit() else f".{node.field_name}")
    if isinstance(node, IndexNode):
        index = node.index_expr
        shown = index.name if isinstance(index, VarNode) else f'"{index.value}"' if isinstance(index, StringNode) else \
            str(index.value) if isinstance(index, NumberNode) else "..."
        return f"{place_text(node.var_name)}[{shown}]"
    return "..."


def place_base_name(expr):
    """اسم المتغير الذي يبدأ منه مكانٌ يُكتب فيه (س، س.حقل، س[ف]، س.أ[ف].ب)، أو None."""
    while True:
        if isinstance(expr, VarNode):
            return expr.name
        if isinstance(expr, str):
            return expr
        if isinstance(expr, GetFieldNode):
            expr = expr.obj_expr
        elif isinstance(expr, IndexNode):
            expr = expr.var_name
        else:
            return None


def shown_type(t):
    """النوع كما يُكتب: collections.Slots[Unit]، بلا «struct» قبل كل اسم."""
    return type_to_source(t) or type_to_arabic(t)


def all_fields(expr):
    """حقول الموضع كلها من متغيره، ولو كان بينها فهارس: a.b[i].c ← ["b", "c"]."""
    fields = []
    while isinstance(expr, (GetFieldNode, IndexNode)):
        if isinstance(expr, GetFieldNode):
            fields.insert(0, expr.field_name)
            expr = expr.obj_expr
        else:
            expr = expr.var_name
    return fields


# دوال التحويل إلى الأنواع ثابتة الحجم (عدد8(س) ...): تقبل بلا_فحص قبلها
SIZED_CONVERSIONS = set(NUMERIC_TYPE_NAMES)


def mentioned_names(node):
    """أسماء المتغيرات المذكورة في جملة أو تعبير (لتحذيرَي خاتمه)."""
    names = set()

    def walk(value):
        if isinstance(value, VarNode):
            names.add(value.name)
        if isinstance(value, ASTNode):
            for key, child in vars(value).items():
                if not key.startswith("sem_"):
                    walk(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                walk(child)

    walk(node)
    if isinstance(node, (AssignNode, IndexAssignNode)):
        names.add(node.var_name)        # الهدف اسم لا عقدة
    return names


def noun_phrase(n, noun):
    """'1 argument' / '3 arguments': العدد مع الاسم مجموعاً إن زاد على واحد."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


# عقد التعابير التي لا فائدة منها كجملة مستقلة
PURE_EXPRESSION_NODES = (
    NumberNode, FloatNode, StringNode, CharNode, BoolNode, NoneNode,
    VarNode, IndexNode, BinaryOpNode, UnaryOpNode, ArrayNode,
    ListNode, DictNode, GetFieldNode,
)


def callee_text(node):
    """نص قصير للتعبير المستدعى في الرسائل: ق[…]، ع.ف، صانع(…)."""
    if isinstance(node, VarNode):
        return node.name
    if isinstance(node, GetFieldNode):
        return f"{callee_text(node.obj_expr)}.{node.field_name}"
    if isinstance(node, IndexNode):
        base = node.var_name if isinstance(node.var_name, str) else callee_text(node.var_name)
        return f"{base}[…]"
    if isinstance(node, FuncCallNode):
        return f"{node.name}(…)"
    if isinstance(node, CallExprNode):
        return f"{callee_text(node.callee)}(…)"
    return "the expression"



def hoist_c_structs(nodes):
    """
    تعريفات هيكل_سي بعد أول تصريح خارجي تُنقل قبله، فلا يهم ترتيبهما في الملف (6.3 في docs/design-0.11.md؛ كان E0155).
    تعريف الهيكل لا أثر له وقت التشغيل، فنقله لا يغيّر المعنى؛ والترتيب بين الهياكل نفسها يبقى.
    """
    first = next((i for i, n in enumerate(nodes) if isinstance(n, ExternFuncNode)), None)
    if first is None:
        return list(nodes)
    late = [n for n in nodes[first:] if isinstance(n, StructDefNode) and getattr(n, "c_layout", False)]
    if not late:
        return list(nodes)
    rest = [n for n in nodes[first:] if not any(n is m for m in late)]
    return list(nodes[:first]) + late + rest

# استدعاءات لا ترجع (6.1 في docs/design-0.11.md): تُعدّ قفزاً في آخر مسار كتلة «والا» وفي فحص الإرجاع
NORETURN_CALLS = frozenset({"panic", "os.exit"})

# حد عمق نسخ المعمَّم (0.16.0، design-generics 3): «هيكل س[ن]: داخل مؤشر[س[قائمة[ن]]]» ينسخ بلا نهاية،
# فيُرفض عند هذا العمق برسالته لا بـ E0385 المضلِّلة. وفوق GENERIC_INSTANCE_WARN نسخة تحذير استشاري (س9).
GENERIC_DEPTH_LIMIT = 10
GENERIC_INSTANCE_WARN = 256


# 0.20.0 (البند 1): خارج الدوال التعريفات وحدها — بلا شيفرة تُنفَّذ وبلا متغيرات
TOP_LEVEL_NODES = (ImportNode, ConstAssignNode, StructDefNode, EnumDefNode, ErrorSetNode,
                   ExternFuncNode, FuncDefNode, NoDefaultNode)

# اسم ما يُكتب في رسالة «هذه الجملة داخل دالة»، بحسب نوع العقدة
TOP_LEVEL_WHAT = {
    "AssignNode": "a variable", "IndexAssignNode": "an assignment to an item",
    "DerefAssignNode": "an assignment through a pointer", "AugAssignNode": "an assignment",
    "SetFieldNode": "an assignment to a field", "FuncCallNode": "a call", "CallExprNode": "a call",
    "IfNode": "an 'if'", "SwitchNode": "a 'match'", "ForInNode": "a 'loop'", "WhileNode": "a 'loop'",
    "UnsafeBlockNode": "a 'danger' block", "UncheckedNode": "an 'unchecked' block",
    "DeferNode": "a 'closure'", "ReturnNode": "a 'return'", "BreakNode": "a 'stop'",
    "ContinueNode": "a 'skip'", "DestructureNode": "an assignment",
}


def mangle_generic(name, type_args):
    """اسم نسخة المعمَّم: «زوج[نص,عدد64]». ثابت مشتق من الأنواع لا من عدّاد (design-generics 4)."""
    return f"{name}[{', '.join(type_to_arabic(t) for t in type_args)}]"

def node_at(line, column):
    """عقدة موضع وحدها، لرسالة تشير إلى سطر وعمود معلومين (0.19.0)."""
    return ASTNode(line, column)


# 0.20.0 (البند 8، قرار المالك): مدمجات حُذفت لأن لها بديلاً واحداً، وبديلُ كلٍّ في رسالتها
REMOVED_BUILTINS = {
    "has": "the key in a map is asked with contains(map, key), as in a list and a text.",
    "substr": "a part of a text is sub(text, start, end) (a view, no allocation); an owned copy of it is "
              "copy(sub(text, start, end)) (and copy(sub(...), allocator) from an allocator).",
}


def is_raw_place(t):
    """عنصر يُعار من كتلة: مؤشر أو شريحة (داخل danger)."""
    return isinstance(t, tuple) and t[0] in ("ptr", "slice")


class SemanticAnalyzer:
    def __init__(self, source_code: str = ""):
        self.source_code = source_code
        self.freed_containers = set()
        self.source_lines = source_code.splitlines() if source_code else []
        # الجذر يحمل سجلات الدوال والهياكل فقط؛ للمتغيرات نطاقات منفصلة
        self.root_scope = SymbolTable()
        self.main_scope = SymbolTable(parent=self.root_scope)
        self.current_scope = self.main_scope

        self.errors = []
        self.warnings = []
        # الأخطاء المعلّقة (0.19.0): {اسم المتغير: (سطر، عمود) إسنادِه} حتى تُقرأ
        # حاويات جاءت من نداء قد يفشل (0.19.0): قيمتها عند الفشل بتات صفرية، فقراءتها قبل فحص
        # الخطأ تُحرَس وقت التشغيل برسالة بدل الانهيار

        self.in_loop = False
        self.loop_depth = 0
        self.current_func = None
        self.current_func_ret_type = None
        self.current_type_params = set()   # معاملات النوع الصريحة للدالة التي يُحلَّل تعريفها الآن
        self.type_param_bindings = {}      # ربطها بأنواع النسخة الجارية (جسم الدالة المعمَّمة)
        self.function_infos = []
        # المتغيرات المسندة حتماً عند النقطة الحالية: مجموعة للبرنامج الرئيسي ثم واحدة لكل دالة قيد
        # التحليل. التعريف يُسجَّل في النطاق عند أول إسناد ولو كان في فرع قد لا يُنفَّذ؛ هذه المجموعات
        # تميّز «معرّف» عن «أُسند له فعلاً في كل المسارات المؤدية إلى هنا».
        self.assigned_stack = [set()]
        # خاتمه: لكل كتلة جارية في الدالة الحالية (أو المستوى الأعلى) قائمة (أسماء ما ذُكر فيها، عقدتها)
        self.defer_frames = []
        self.unassigned_reported = set()
        # 0.20.0 (البند 3): المتغير المُسنَد الذي لا يُقرأ خطأ. إطار لكل دالة قيد التحليل (وإطار
        # للمستوى الأعلى): أسماؤه المعرَّفة بإسناد، وما قُرئ منها. والقراءة تُعلَّم في أقرب إطار
        # يعرّف الاسم، وفي reads_any معاً (فاسم المستوى الأعلى يُفحص بها آخر البرنامج).
        self.decl_frames = []
        self.reads_any = set()
        self.top_unread = []            # (مفتاح الوحدة، الاسم، العقدة) للمستوى الأعلى
        self.unread_reported = set()
        self.no_read_mark = 0           # س += .. ليست قراءة لـس
        # مواضع الصيغ القديمة مع النوع الذي استُنتج لها؛ يقرؤها fixer.py (الخيار --fix)
        self.fixes = []
        self.struct_defs = []           # (الاسم، تعريفه) لكل هيكل، للفحص الختامي
        self.struct_sites = {}          # اسم الهيكل -> (سطر، عمود) تعريفه الوحيد
        # الهياكل والتعدادات المعمَّمة (0.16.0، design-generics القسم 3): القالب يُسجَّل باسمه بلا معاملات،
        # ولكل تركيبة أنواع ملموسة نسخة باسم مشوَّه «الاسم[نوع,نوع]» هي نوع مستقل (هيكل أو تعداد عادي).
        self.generic_struct_templates = {}      # الاسم -> {type_params, node, module}
        self.generic_enum_templates = {}        # الاسم -> {type_params, node, module}
        self.generic_instances = {}             # (الاسم، أنواع ملموسة) -> الاسم المشوَّه
        self.generic_depth = 0                  # عمق النسخ الجاري (حد GENERIC_DEPTH_LIMIT)
        self.generic_binding_stack = []          # ربط معاملات النوع للنسخة التي تُبنى الآن
        self.generic_warned = set()             # أسماء حُذِّر لها فوق 256 نسخة (تحذير واحد لكل اسم)
        self.derived = {}                        # مفتاح النوع -> المقارنات المشتقة له (0.20.0، البند 4)
        self.type_sites = {}           # الهيكل أو التعداد -> (وحدته، عقدة تعريفه): لـcheck_sizes
        self.forward_structs = set()    # أسماء هياكل المستوى الأعلى التي يجوز ذكرها قبل تعريفها
        self.defining_struct = None     # الهيكل الذي يُحلَّل نوع أحد حقوله الآن
        self.struct_table = {}          # اسم الهيكل -> تخطيطه؛ يُعلَّق على كل تعريف ليقرأه المولّد
        self.c_structs = {}             # هيكل_سي: اسمه -> معبّأ؟ (يُعلَّق مع جدول الهياكل)
        self.opaque_structs = set()     # هيكل_سي بلا جسم (0.14.0): يُستعمل مؤشراً وحده
        self.opaque_pointee = None      # اسم الهيكل الذي يُحَل الآن نوعاً مباشراً لـ مؤشر[...]
        # برنامج متعدد الملفات (modules.Program): لكل وحدة نطاقها الأعلى ونصها. None لبرنامج من ملف واحد
        self.allow_ffi = True           # --no-ffi: تصريح «خارجي» خارج المكتبة القياسية خطأ
        self.allow_system = True        # --no-system: استيراد ملفات ونظام في برنامج المستخدم خطأ (للملعب)
        # الطبقة المنخفضة (docs/low-level.md)
        self.allow_unsafe = True        # --no-unsafe: «خطر» خارج المكتبة القياسية خطأ
        self.warn_unproven = False      # --warn-unproven: يعرض ما لا يثبته المجمّع (warning_policy)
        # --strict-memory (درجة الذاكرة 2): كل حجز يلزمه تحرير مثبت. افتراضي للمكتبة القياسية وحدها
        self.strict_memory = False
        # --check --library (0.20.3): ملف مكتبة. لا func main فيه، ودوالّه تُفحص كأن مستورداً يستدعيها
        self.library = False
        # --symbols: افحص كل دالة أنواع معاملاتها مكتوبة، ولو لم تُستدعَ، كي تُعرف أنواع ما فيها
        self.analyze_everything = False
        self.advise_manual = False      # --strict: تحذير استشاري عند جديد/حرر/محتوى واستدعاء «خارجي» في برنامج المستخدم
        self.narrowing = [{}]           # تضييق ن؟ (القسم 14.1): مكدس {مفتاح المتغير: النوع الداخلي}، مستوى لكل كتلة
        # مجموعات الأخطاء (0.11.0، docs/design-0.11.md القسم 2.7): ما قد ترجعه كل دالة، وحالات على الأخطاء تُفحص بعد التحليل
        self.error_sources = {}         # اسم الدالة → {(الصنف، البيانات، القيد): موضعه}
        self.error_switches = []        # (حالات، المصدر، القيد، الوصف، الوحدة)
        self.error_bindings = [{}]      # «خ» في والا خ: → (المصدر، القيد)
        self.unsafe_depth = 0           # > 0 داخل كتلة خطر أو جسم دالة خطر
        self.unsafe_sites = {"block": set(), "function": set()}     # مواضعها في برنامج المستخدم (للخلاصة)
        self.element_context = 0        # > 0 أثناء حلّ نوع العنصر في مؤشر[...] و شريحة[...] (تُقبل أنواع الحجم الثابت)
        # هل تُفحص الدوال التي لم تُستدعَ في الوحدات المستوردة؟ الفحص (--check) نعم؛ التشغيل العادي يفحص
        # الملف الرئيسي كاملاً والمستدعى فقط من الوحدات (زمن الاستيراد)
        self.check_unused_in_imports = True
        self.program = None
        self.module = None
        # بلا_افتراضي (docs/manual-memory.md، القسم 2.11): الوحدات التي تبدأ بالترويسة، والعلَم للبرنامج كله
        self.no_default_flag = False            # --no-default-allocator: كل وحدة غير المكتبة القياسية
        self.no_default_keys = set()            # مفاتيح الوحدات بالترويسة (None لبرنامج من ملف واحد)
        self.no_default_headers = set()         # id ترويسة في أول ملفها (غيرها خطأ)
        self.contexts = {}              # مفتاح الوحدة -> {"module", "scope", "assigned"}

    # ------------------------------------------------------------ الأخطاء

    def make_error(self, message, node, hint=None, length=None, notes=None, column=None, fix=None):
        line = getattr(node, "line", 0)
        col = column if column is not None else getattr(node, "column", 0)
        error = CompilerError(
            message, line, col, self.source_code,
            kind=PHASE_SEMANTIC, hint=hint, length=length or 1, notes=notes, file=self.file_label(),
            path=self.module.path if self.module is not None else None,
        )
        # fix: تعديلات الترحيل (diagnostics.CompilerError.migration_fixes)، كل منها (السطر، العمود، الطول، النص)
        error.migration_fixes = [{"line": f[0], "column": f[1], "length": f[2], "text": f[3],
                                  "kind": f[4] if len(f) > 4 else "replace"} for f in fix or ()]
        return error

    def raise_error(self, message, node, hint=None, length=None, notes=None, column=None, fix=None):
        raise self.make_error(message, node, hint, length, notes, column, fix)

    def report(self, message, node, hint=None, length=None, notes=None, column=None, fix=None):
        """يسجل الخطأ دون إيقاف الفحص."""
        self.errors.append(self.make_error(message, node, hint, length, notes, column, fix))

    def warn(self, message, node, hint=None, length=None):
        """
        تحذير، ومصيره من warning_policy (قرار المالك 2026-11-09): المؤكد يصير خطأ ترجمة، وما لا
        يثبته المجمّع لا يُعرض إلا مع --warn-unproven.
        """
        fate = warning_policy.severity(lookup_id(PHASE_SEMANTIC, SEVERITY_WARNING, message))
        if fate == "error":
            self.errors.append(self.make_error(message, node, hint=hint, length=length))
            return False
        if fate == "unproven" and not self.warn_unproven:
            return False
        line = getattr(node, "line", 0)
        col = getattr(node, "column", 0)
        warning = CompilerError(
            message, line, col, self.source_code,
            kind=PHASE_SEMANTIC, hint=hint, length=length or 1, severity=SEVERITY_WARNING,
            file=self.file_label(), path=self.module.path if self.module is not None else None,
        )
        self.warnings.append(warning)
        return True

    def warn_advisory(self, message, node, hint=None, length=None, extra_hint=None):
        """
        تحذير استشاري (لا يصير خطأ مع --strict). يمرّ بسياسة التحذيرات كغيره، فقد تُسقطه أو ترفعه
        خطأً؛ ولا يُلمس warnings[-1] إلا إن بقي تحذيراً فعلاً.
        """
        if not self.warn(message, node, hint=hint, length=length):
            return False
        self.warnings[-1].advisory = True
        if extra_hint:
            self.warnings[-1].hint = (self.warnings[-1].hint or "") + extra_hint
        return True

    def removed_form(self, message, node, hint, length=None):
        """صيغة أُزيلت في 0.8.0 (كانت مهجورة بتحذير): خطأ ترجمة لا يوقف الفحص، و--fix يكتب البديل (self.fixes)."""
        error = self.make_error(message, node, hint + " (or run --fix and it writes them for you)", length)
        error.removed_form = True
        self.errors.append(error)

    # ------------------------------------------------------------ الوحدات

    def file_label_of(self, module_key):
        """اسم ملف وحدة كما يظهر في تشخيصاتها (None في برنامج من ملف واحد)."""
        if self.program is None or module_key is None or not self.program.multi_file:
            return None
        return self.contexts[module_key]["module"].display

    def file_label(self):
        """اسم الملف في التشخيص: يُذكر في برنامج متعدد الملفات فقط."""
        if self.program is not None and self.program.multi_file and self.module is not None:
            return self.module.display
        return None

    def enter_module(self, key):
        """ينتقل إلى سياق وحدة (نصها ونطاقها الأعلى) ويرجع مفتاح السياق السابق."""
        previous = self.module.key if self.module is not None else None
        if key is None or key == previous or key not in self.contexts:
            return previous
        if previous is not None:
            self.contexts[previous]["assigned"] = self.assigned_stack[0]
        context = self.contexts[key]
        self.module = context["module"]
        self.source_code = self.module.code
        self.source_lines = self.source_code.splitlines()
        self.main_scope = context["scope"]
        self.assigned_stack[0] = context["assigned"]
        return previous

    def module_constant(self, key, name, node):
        symbol = self.contexts[key]["scope"].symbols.get(name)
        if symbol is None:
            return None
        node.sem_module = key           # الشجرة المنوَّعة: الثابت يعيش في نطاق تلك الوحدة
        return symbol["symbol"]

    def other_module_hint(self, name, callable_wanted):
        """اسم غير معرَّف هنا لكنه في وحدة محمَّلة لم يستوردها هذا الملف، أو متغير خاص بوحدة مستوردة."""
        if self.program is None or self.module is None:
            return None
        imported = {m.key for _n, m, _a in self.module.imports}
        for module in self.program.modules:
            if module is self.module:
                continue
            exported = module.exports(name) if callable_wanted else module.exports_constant(name)
            if exported and module.key not in imported and not module.is_main:
                return (f"'{name}' is defined in the module '{module.name}', which this file has not imported "
                        f"(an import does not pass through modules); add at the top of the file: import {module.name}")
        return None

    # --------------------------------------------------------- الواجهة العامة

    def analyze_program(self, nodes):
        """
        يفحص البرنامج كاملاً ويرجع (الأخطاء، التحذيرات). nodes: جمل برنامج من ملف واحد، أو
        modules.Program (وحداته مرتبة بحيث يسبق المستورَد مستورِده، ولكلٍّ نطاقه الأعلى).
        """
        program = nodes if hasattr(nodes, "modules") else None
        all_nodes = program.all_nodes() if program is not None else nodes
        # الحاويات (قائمة، قاموس) التي يحررها البرنامج في أي موضع: المولّد يفحص «لاشيء» عند قراءتها وحدها (القسم 1 من 0.10)
        self.freed_containers = set()
        for key, module_nodes in ([(m.key, m.nodes) for m in program.modules] if program is not None else [(None, nodes)]):
            if module_nodes and isinstance(module_nodes[0], NoDefaultNode):
                self.no_default_keys.add(key)
                self.no_default_headers.add(id(module_nodes[0]))
        # التعدادات (تعداد الاسم:) تُعرف قبل التحليل: نوع يُذكر قبل سطر تعريفه كالهياكل (docs/enums.md)
        lang_types.ENUMS.clear()
        lang_types.ENUM_INFO.clear()
        lang_types.TUPLES.clear()
        lang_types.STRUCTS, lang_types.C_STRUCTS = self.struct_table, self.c_structs
        lang_types.GENERIC_INSTANCE_ARGS.clear()
        # القدرات (0.20.0، البند 4): المدمجة في جدول ثابت، والهياكل والتعدادات يحسبها هذا المحلل
        lang_types.BUILTIN_CAPS.clear()
        lang_types.BUILTIN_CAPS.update(lang_types.builtin_capabilities())
        lang_types.STRUCT_SUPPORTS = self.type_supports
        SymbolTable.SHARED_STRUCTS.clear()
        for n in all_nodes:
            # التعداد المعمَّم (0.16.0): القالب ليس نوعاً؛ نسخه تُسجَّل عند استعمالها
            if isinstance(n, EnumDefNode) and n.type_params:
                continue
            if isinstance(n, EnumDefNode) and n.name not in lang_types.ENUMS:
                lang_types.ENUMS[n.name] = [m for m, _l, _c in n.members]
                # القيم والعرض (0.14.0): تُحسب هنا لأن النوع يُذكر قبل سطره؛ وتُفحص في visit_EnumDefNode
                width_name = str(n.width) if n.width is not None else None
                width = lang_types.TYPE_ALIASES.get(width_name, width_name)
                width = ARABIC_TYPES.get(width, None) if width is not None else "i32"
                values, previous = [], -1
                for given in n.values:
                    previous = given if given is not None else previous + 1
                    values.append(previous)
                is_tagged = any(bool(p) for p in n.payloads)
                lang_types.ENUM_INFO[n.name] = {
                    "values": values, "width": width if lang_types.is_integer(width) else "i32",
                    "is_tagged_union": is_tagged,
                    "payloads": [],           # يُملأ بالأنواع المحلولة في visit_EnumDefNode
                }
        # قوالب المعمَّم (0.16.0): تُعرف قبل التحليل كالتعدادات، فنوع معمَّم يُذكر في توقيع قبل سطر تعريفه
        self.generic_struct_templates.clear()
        self.generic_enum_templates.clear()
        self.generic_instances.clear()
        lang_types.STD_TEMPLATES.clear()
        self.generic_warned.clear()
        for n in all_nodes:
            if isinstance(n, StructDefNode) and n.type_params:
                self.generic_struct_templates.setdefault(
                    n.struct_name, {"type_params": list(n.type_params), "node": n, "module": None})
            elif isinstance(n, EnumDefNode) and n.type_params:
                self.generic_enum_templates.setdefault(
                    n.name, {"type_params": list(n.type_params), "node": n, "module": None})
        # أسماء الأخطاء (اخطاء:) في كل ملفات البرنامج: عامة، تُعرف قبل تحليل أي ملف (docs/errors-design.md)
        lang_types.ERROR_NAMES[:] = list(STANDARD_ERRORS)
        self.pub_errors = {name for n in all_nodes if isinstance(n, ErrorSetNode) and getattr(n, "pub", False) for name, _l, _c in n.names}
        for n in all_nodes:
            if isinstance(n, ErrorSetNode):
                for name, _line, _col in n.names:
                    if name not in lang_types.ERROR_NAMES:
                        lang_types.ERROR_NAMES.append(name)
        # هياكل المستوى الأعلى المكتوبة أنواع حقولها كلها: يجوز لهيكل قبلها أن يذكرها عبر قائمة أو قاموس
        self.forward_structs = {
            n.struct_name for n in all_nodes
            if isinstance(n, StructDefNode) and all(f.type_expr is not None for f in n.fields)
        }
        if program is None:
            nodes[:] = hoist_c_structs(nodes)
            self.check_top_level_declarations(nodes)
            main_node = self.check_main_exists(nodes)
            self.decl_frames.append({"vars": {}, "reads": set()})    # 0.20.0 (البند 3)
            self.analyze_block(nodes)
            self.close_decl_frame(top_level=True)
            self.analyze_main(main_node)             # 0.20.0 (البند 1): main مستدعاة من نقطة البدء
        else:
            for module in program.modules:
                module.nodes[:] = hoist_c_structs(module.nodes)
            main_node = self.check_main_exists(program.main.nodes)
            self.program = program
            self.warnings.extend(program.warnings)
            if any(m.is_std and m.uid == "collections" for m in program.modules):
                lang_types.STD_TEMPLATES.update((lang_types.SLOTS, lang_types.HANDLE))
            for module in program.modules:
                self.contexts[module.key] = {
                    "module": module, "scope": SymbolTable(parent=self.root_scope), "assigned": set(),
                }
            if not self.allow_system:
                self.check_system_imports(program)
            for module in program.modules:
                self.enter_module(module.key)
                self.current_scope = self.main_scope
                self.check_top_level_declarations(module.nodes)   # 0.20.0 (البند 1): في سياق ملفها
                self.decl_frames.append({"vars": {}, "reads": set()})    # 0.20.0 (البند 3)
                self.analyze_block(module.nodes)
                self.close_decl_frame(top_level=True)
                if module is program.main:
                    self.analyze_main(main_node)     # 0.20.0 (البند 1): main مستدعاة من نقطة البدء
        self.check_sizes()
        if self.library or self.analyze_everything:
            self.analyze_uncalled()
        if not self.errors:
            # تحليلة الهروب الواحدة: ملخص لكل دالة، وتحذيرا الذاكرة E0471 وE0472 (0.13.0، memory_check.py)، قبل فحص
            # الدوال غير المستدعاة (ما لا يُستدعى لا يسرّب)
            from .memory_check import MemoryCheck
            MemoryCheck(self).run(program, nodes if program is None else None)
        if not self.errors:
            from .ownership import OwnershipCheck       # المالك الواحد (0.21.0)
            OwnershipCheck(self).run(program, nodes if program is None else None)
        self.finalize()
        # 0.20.0 (البند 3): بعد كل الوحدات ودوالها، والدوال غير المستدعاة تُحلَّل في finalize
        self.check_top_unread()
        self.check_error_sets()
        if program is not None:
            program.freed_containers = self.freed_containers
        return self.errors, self.warnings

    def held_by_value(self, t):
        """أسماء الأنواع (هياكل وصفوف وتعدادات) التي تسكن قيمة من t نفسها: لا ما وراء قائمة أو قاموس أو مؤشر."""
        if not isinstance(t, tuple) or not t or lang_types.is_pointer_like(t):
            return []
        if t[0] in ("struct", "enum"):
            return [t[1]]
        return self.held_by_value(t[1]) if t[0] in ("array", "opt", "fallible") else []

    def type_parts(self, name):
        """[(الحقل، نوعه)] لهيكل أو صف أو تعداد."""
        if name in self.struct_table:
            return list(zip(*self.struct_table[name]))
        return [part for payload in lang_types.ENUM_INFO.get(name, {}).get("payloads", []) for part in payload]

    def check_sizes(self):
        """
        نوع يسكن نفسه لا حجم له: مباشرة، أو في اختياري، أو عبر صف أو مصفوفة أو تعداد أو هيكل آخر (0.25.0؛ كان المجمّع يسقط في بعضها).
        يُبلَّغ كل دور مرة، عند أول حقل فيه كتبه المبرمج.
        """
        def circle(start):
            """الحقول من start إليه نفسه، أو None."""
            stack, seen = [(start, [])], set()
            while stack:
                name, path = stack.pop()
                for field, t in self.type_parts(name):
                    for inner in self.held_by_value(t):
                        if inner == start:
                            return path + [(name, field)]
                        if inner not in seen:
                            seen.add(inner)
                            stack.append((inner, path + [(name, field)]))
            return None

        told = set()
        back = self.module.key if self.module is not None else None
        for name, (module, node) in list(self.type_sites.items()):
            path = circle(name) if name not in told else None
            if path is None:
                continue
            told.update(n for n, _f in path)
            self.enter_module(module)
            shown, field = name, path[0][1]
            at = next((f for f in getattr(node, "fields", ()) if f.name == field), None)
            through = " -> ".join(type_to_arabic(("struct", n)) if n in lang_types.TUPLES else n for n, _f in path[1:])
            self.report(f"'{shown}' holds itself in the field '{field}'" + (f" through {through}" if through else "") + ", so it has no size",
                        at or node, length=len(field) if at is not None else 1,
                        hint=f"to hold several use dynlist[{shown}]. to know one without owning it (a parent, the next one) keep all of them in one collections.Slots[{shown}], and its handle here:  {field} collections.Handle[{shown}]? = nil")
        self.enter_module(back)

    SYSTEM_MODULES = ("fs", "os")

    # ------------------------------------- المستوى الأعلى وmain (0.20.0، البند 1)

    def check_top_level_declarations(self, nodes):
        """خارج الدوال التعريفات وحدها: import وconst وstruct وenum وerrors وextern وfunc."""
        outside = [n for n in nodes if not isinstance(n, TOP_LEVEL_NODES)]
        if not outside:
            return
        node = outside[0]
        what = TOP_LEVEL_WHAT.get(type(node).__name__, "this statement")
        extra = len(outside) - 1
        more = (f" and {extra} more statement{'s' if extra > 1 else ''} like it in this file."
                if extra else "")
        # ملف مكتبة لا main فيه: جمله تنتقل إلى دوالّه هي
        library = self.library or (self.module is not None and not self.module.is_main)
        where = ("put them inside this file's functions (a module has no 'main'), or make the value a "
                 "top-level  const" if library else
                 "put the statements in  func main():  — and what a function of yours reads from them "
                 "becomes a parameter or a top-level const")
        self.report(
            f"{what} is outside the functions: a program's statements live in 'main'", node,
            hint=("outside the functions there are only: import, const, struct, enum, errors, extern and func. "
                  f"{where}. scripts/migrate_0_20.py converts a program written for 0.19." + more),
        )

    def check_main_exists(self, nodes):
        """الملف الرئيسي فيه  func main()  (أو  func main() error?)، بلا معاملات. ترجع عقدتها."""
        mains = [n for n in nodes if isinstance(n, FuncDefNode) and n.name == "main"]
        if not mains and self.library:
            return None
        if not mains:
            where = nodes[0] if nodes else None
            self.report(
                "the program has no  func main()", where,
                hint=("the program starts at 'main': write  func main():  and put the statements in it. "
                      "scripts/migrate_0_20.py converts a program written for 0.19."),
            )
            return
        node = mains[0]
        if node.params:
            self.report(
                "'main' takes no parameters", node, length=len("main"),
                hint=("the program's arguments are read with  os.args()  from the 'os' module, "
                      "not as parameters of 'main'."),
            )
            return None
        ret = node.return_type
        fallible = bool(getattr(ret, "fallible", False))
        written = str(ret) if ret is not None else "void"
        if not fallible and written != "void":
            self.report(
                f"'main' returns '{written}': it returns nothing, or an error with  error?", node,
                length=len("main"),
                hint=("write  func main():  — or  func main() error?:  to end the program with an "
                      "unhandled error. to end it with a number use  os.exit(n)."),
            )
            return None
        # يقرؤه مولّد الكود: نداء 'main' من نقطة البدء، وخطأها خطأ لم يُعالَج
        node.sem_main_fallible = fallible
        return node

    def analyze_main(self, node):
        """جسم main يُحلَّل كأي دالة مستدعاة: نقطة البدء تناديها، فأخطاؤها أخطاء لا تحذيرات «لم تُستدعَ»."""
        if node is None:
            return
        info = next((i for i in self.function_infos if i["node"] is node), None)
        if info is None or info["ret_type"] == UNKNOWN:
            return
        node.sem_main_ret = info["ret_type"]      # يقرؤه مولّد الكود لتوقيع النداء من نقطة البدء
        self.instantiate(info, (), node)

    def check_system_imports(self, program):
        """--no-system: برنامج المستخدم لا يستورد وحدتي الملفات والنظام (لا ملفات ولا بيئة ولا وسائط ولا إنهاء)."""
        for module in program.modules:
            if module.is_std:
                continue
            self.enter_module(module.key)
            for node, imported, _alias in module.imports:
                if imported.is_std and imported.name in self.SYSTEM_MODULES:
                    self.report(
                        f"the module '{imported.name}' is refused by the --no-system option", node, length=len("import"),
                        hint="this mode is for the playground: no files, no environment variables and no arguments. What is available from the standard library: math and random.")

    def analyze(self, node):
        """إرسال إلى دالة الزيارة المناسبة (قد يرفع CompilerError)."""
        if node is None:
            return None
        if isinstance(node, list):
            return self.analyze_block(node)
        pre = node.__dict__.pop("_pre_analyzed", None) if isinstance(node, ASTNode) else None
        if pre is not None:
            return pre                          # حُلّل قبلُ (الاستدعاء الموحَّد) ونوعه معلَّق عليه
        method_name = f"visit_{type(node).__name__}"
        visitor = getattr(self, method_name, self.generic_visit)
        result = visitor(node)
        if result is not None:
            # الشجرة المنوَّعة: النوع النهائي للتعبير يُعلَّق على عقدته (الجمل ترجع None)
            node.sem_type = result
        return result

    def generic_visit(self, node):
        return None

    def analyze_block(self, stmts):
        self.defer_frames.append([])
        self.push_narrowing({})
        try:
            return self._analyze_block(stmts)
        finally:
            self.last_block_narrowing = self.narrowing[-1]     # تضييق نهاية الكتلة: يجمعه analyze_branches
            self.pop_narrowing()
            self.defer_frames.pop()

    def _analyze_block(self, stmts):
        res = None
        terminated_by = None
        warned = False
        for stmt in stmts:
            if terminated_by and not warned:
                self.warn(
                    "this code will never run",
                    stmt,
                    hint=f"the '{terminated_by}' statement before it ends this block's execution.",
                )
                warned = True
            errors_before = len(self.errors)
            res = self.analyze_statement(stmt)
            if isinstance(stmt, IfNode):
                # «اذا س == لاشيء:» ثم قفز، بلا غير ذلك: ما بعدها في الكتلة يرى س من نوعه الداخلي (وعكسها)
                if not stmt.else_body and self.terminates(stmt.body):
                    self.narrowing[-1].update(self.narrowing_facts(stmt.condition, False))
            if len(self.errors) == errors_before:   # لا نحذّر بعد جملة خاطئة أصلاً
                if isinstance(stmt, ReturnNode):
                    terminated_by = "return"
                elif isinstance(stmt, BreakNode):
                    terminated_by = "stop"
                elif isinstance(stmt, ContinueNode):
                    terminated_by = "skip"
        return res

    # ----------------------------------------------- «قد يُستخدم قبل إسناده»

    @property
    def assigned(self):
        return self.assigned_stack[-1]

    @assigned.setter
    def assigned(self, value):
        self.assigned_stack[-1] = value

    def check_assigned(self, name, node):
        """يحذّر إن قُرئ متغير معرّف لكنه لم يُسند له في كل المسارات المؤدية إلى هذا الموضع."""
        local = self.current_scope.contains_locally(name)
        known = name in self.assigned if local else name in self.assigned_stack[0]
        if known:
            return
        if name in getattr(self, "no_place", ()):
            self.raise_error(f"'{name}' has nothing in its 'ifnil' block", node, length=len(name), hint="the block runs when there is nothing there. leave with return, skip or stop.")
        if any(name in names for names in getattr(self, "no_value", ())):
            self.raise_error(f"'{name}' has no value here: the call that gives it failed", node, length=len(name),
                             hint=f"give it one first:  {name} = ...")
        symbol = self.current_scope.lookup(name)
        if symbol is not None and symbol.place is not None:
            self.raise_error(f"'{name}' may name nothing here: on some way to this line it was not given a place", node, length=len(name),
                             hint=f"write  {name} = &...  before the condition or the loop that gives it one.")
        try:
            node.maybe_unassigned = True       # مولّد الكود يضيف فحصاً وقت التشغيل للحاويات
        except AttributeError:
            pass
        key = (name, getattr(node, "line", 0), getattr(node, "column", 0))
        if key in self.unassigned_reported:
            return
        self.unassigned_reported.add(key)
        self.warn(
            f"the variable '{name}' may be used here before a value is assigned to it", node,
            hint="assign it an initial value before the condition or the loop that defines it; if that path never runs its value is zero or empty.",
            length=len(name),
        )

    @staticmethod
    def is_noreturn_call(node):
        """استدعاء لا يرجع: خطا_قاتل، ونظام.انهِ (الاسم الداخلي المؤهَّل بعد محمّل الوحدات)."""
        return isinstance(node, FuncCallNode) and node.name in NORETURN_CALLS

    def terminates(self, stmts):
        """هل تنتهي الكتلة حتماً بخروج (ارجع/توقف/تجاوز، أو استدعاء لا يرجع)، فلا يتابع التنفيذ ما بعدها؟"""
        for s in stmts:
            if isinstance(s, (ReturnNode, BreakNode, ContinueNode)) or self.is_noreturn_call(s):
                return True
            if isinstance(s, UnsafeBlockNode) and self.terminates(s.body):
                return True
            if isinstance(s, IfNode) and s.else_body and self.terminates(s.body) and self.terminates(s.else_body):
                return True
            # 0.23.0: match فيها كل الحالات وكلها تخرج، و«loop:» بلا stop. وفي كتلة iferr هما أكثر ما يُكتب
            if isinstance(s, SwitchNode) and self.covers_all(s) and all(self.terminates(c.body) for c in s.cases):
                return True
            if isinstance(s, WhileNode) and isinstance(s.condition, BoolNode) and s.condition.value and not self.can_stop(s.body):
                return True
        return False

    def can_write_error(self, name):
        """هل يُكتب error.name في الملف الجاري؟ خاص ملف آخر لا يُكتب، ولا يعرفه إلا case _."""
        module = self.module
        return name in STANDARD_ERRORS or name in self.pub_errors or module is None or name in [module.internal(n) for n in module.errors]

    def covers_all(self, s):
        """match تذكر كل ما قد يكون: فرع افتراضي، أو كل أعضاء تعداد، أو كل أخطاء نداء."""
        return any(c.is_default for c in s.cases) or self.covers_enum(s) or getattr(s, "sem_error_switch", False) or self.covers_error(s)

    # ------------------------------------------- تضييق النوع الاختياري (0.11.0، القسم 14.1)

    @staticmethod
    def describe_operand(node):
        return node.name if isinstance(node, VarNode) else "the value"

    def symbol_key(self, name):
        """هوية المتغير للتضييق: النطاق الذي عُرّف فيه واسمه."""
        scope = self.current_scope
        while scope is not None:
            if name in scope.symbols:
                return (id(scope), name)
            scope = scope.parent
        return None

    def narrowed_type(self, name):
        key = self.symbol_key(name)
        return self.narrowing[-1].get(key) if key is not None else None

    def narrowing_facts(self, cond, positive):
        """المتغيرات التي يثبت الشرط أنها ليست لاشيء حين يكون صواباً (positive) أو خطاءً: {مفتاح: النوع الداخلي}."""
        if not isinstance(cond, BinaryOpNode):
            return {}
        if cond.op in ("!=", "=="):
            var = cond.left if isinstance(cond.right, NoneNode) else cond.right if isinstance(cond.left, NoneNode) \
                else None
            if (cond.op == "!=") != positive:
                return {}
            key, declared = self.place_key(var)
            if key is None or not is_optional(declared):
                return {}
            return {key: declared[1]}
        if cond.op == "and" and positive or cond.op == "or" and not positive:
            facts = dict(self.narrowing_facts(cond.left, positive))
            facts.update(self.narrowing_facts(cond.right, positive))
            return facts
        return {}

    def place_key(self, node):
        """(مفتاح الموضع، نوعه المعلن): متغير، أو حقل في هيكل يملكه متغير (t.due، t.owner.name). أو (None, None)."""
        fields = []
        declared = getattr(node, "sem_declared", None)
        while isinstance(node, GetFieldNode):
            held = getattr(node.obj_expr, "sem_type", None)
            if not (isinstance(held, tuple) and held and held[0] == "struct") or getattr(node, "sem_enum_value", None) is not None:
                return None, None           # ما وراء مؤشر قد يغيّره غيره
            fields.append(node.field_name)
            node = node.obj_expr
        if not isinstance(node, VarNode) or getattr(node, "module_key", None) is not None:
            return None, None
        key, symbol = self.symbol_key(node.name), self.current_scope.lookup(node.name)
        if key is None or symbol is None:
            return None, None
        return key + tuple(reversed(fields)), declared if fields else symbol.type

    def forget_place(self, name, fields=()):
        """كُتب في الموضع أو أُعير بـ&: لا يبقى مضيَّقاً، ولا ما تحته."""
        key = self.symbol_key(name) if name else None
        if key is not None:
            at = key + tuple(fields)
            for level in self.narrowing:
                for known in [k for k in level if k[:len(at)] == at]:
                    del level[known]

    # unit = &units[i]: لشيء واحد اسمان، فما يُكتب بأحدهما يُبطل ما عُرف بالآخر. places: لكل اسم أصله [(الأصل، الحقول في الطريق إليه)]

    def relatives(self, key):
        """{هوية اسم: حقول طريقه} لكل اسم قد يصل إلى ما يصل إليه هذا: أصله، وما أُخذ من أصله."""
        places = self.__dict__.setdefault("places", {})
        found, waiting = {}, [key]
        while waiting:
            at = waiting.pop()
            if at in found:
                continue
            found[at] = {f for _base, fields in places.get(at, ()) for f in fields}
            waiting += [base for base, _f in places.get(at, ())] + [n for n, origins in places.items() if any(base == at for base, _f in origins)]
        return found

    def place_written(self, place):
        """كُتب في الموضع (أو أُعير): ما عُرف عنه باسم آخر لا يبقى."""
        name = place_base_name(place)
        key = self.symbol_key(name) if name else None
        if key is None or not self.__dict__.get("places"):
            return
        family = self.relatives(key)
        if len(family) == 1:
            return
        fields = all_fields(place)
        above = family.pop(key)
        for level in self.narrowing:
            for known in [k for k in level if k[:2] in family]:
                theirs, origin = known[2:], family[known[:2]]
                if not fields or not theirs or fields[-1] in theirs or fields[-1] in origin or theirs[-1] in fields or theirs[-1] in above:
                    del level[known]

    @staticmethod
    def field_path(node):
        """(اسم المتغير، حقوله) لموضع حقل، أو (None, ())."""
        fields = []
        while isinstance(node, GetFieldNode):
            fields.append(node.field_name)
            node = node.obj_expr
        return (node.name, tuple(reversed(fields))) if isinstance(node, VarNode) else (None, ())

    def push_narrowing(self, facts):
        level = dict(self.narrowing[-1])
        level.update(facts)
        self.narrowing.append(level)

    def pop_narrowing(self):
        self.narrowing.pop()

    def after_assignment(self, name, var_type, val_type):
        """إسناد قيمة قد تكون لاشيء يلغي التضييق في كل المستويات؛ وقيمة غير اختيارية تضيّقه في الكتلة الجارية."""
        key = self.symbol_key(name)
        if key is None:
            return
        if not is_optional(var_type):
            self.forget_place(name)
            return
        self.forget_place(name)
        if val_type not in ("none", UNKNOWN) and not is_optional(val_type):
            self.narrowing[-1][key] = var_type[1]

    def forget_assigned_in(self, stmts):
        """قبل جسم حلقة: ما يُسند إليه في الجسم لا يبقى مضيَّقاً (الدورة التالية تراه بعد الإسناد)."""
        names = set()

        def walk(node):
            if isinstance(node, SetFieldNode):
                name, fields = self.field_path(node.obj_expr)
                names.add((name, fields + (node.field_name,)))
            if isinstance(node, RefNode):
                names.add(self.field_path(node.place_expr))
                base = place_base_name(node.place_expr)         # وما يُعطى اسماً في الجسم قد يُكتب فيه بذلك الاسم
                if base is not None:
                    names.add((base, tuple(all_fields(node.place_expr)[:1])))
            if isinstance(node, list):
                for n in node:
                    walk(n)
                return
            if isinstance(node, (AssignNode, AugAssignNode)):
                names.add((node.var_name if isinstance(node, AssignNode) else getattr(node.target, "name", None), ()))
            for value in getattr(node, "__dict__", {}).values():
                if isinstance(value, (list, ASTNode)):
                    walk(value)
        walk(stmts)
        for name, fields in names:
            if isinstance(name, str):
                self.forget_place(name, fields)
                at = VarNode(name)
                for f in fields:
                    at = GetFieldNode(at, f)
                self.place_written(at)

    class Siblings:
        """
        فروع متبادلة (0.22.1): كل فرع يبدأ مما قبلها كلها، لا مما فعله أخوه. فالإسناد في فرع لا يُبطل فحص nil في غيره. وما بعدها: ما بقي مضيَّقاً في
        كل طريق يصل.
        """
        def __init__(self, analyzer, may_skip):
            self.an = analyzer
            self.narrowing = [dict(level) for level in analyzer.narrowing]
            self.reached = [[dict(level) for level in self.narrowing]] if may_skip else []

        def begin(self):
            self.an.narrowing[:] = [dict(level) for level in self.narrowing]

        def end(self, goes_on):
            if goes_on:
                self.reached.append([dict(level) for level in self.an.narrowing])

        def done(self):
            if self.reached:
                self.an.narrowing[:] = [{k: v for k, v in levels[0].items() if all(o.get(k) == v for o in levels[1:])}
                                        for levels in zip(*self.reached)]

    def analyze_branches(self, branches, may_skip, narrowings=None, error_restrictions=None):
        """
        يحلل فروعاً بديلة (جسما اذا/غير ذلك، فروع حالات) من حالة الإسناد نفسها، ثم يجعل الحالة
        بعدها تقاطع ما أُسند في الفروع التي يتابع التنفيذ بعدها. may_skip: قد لا يُنفَّذ أي فرع.
        """
        before = set(self.assigned)
        outcomes = [before] if may_skip else []
        # التضييق بعد الفروع: ما يثبت في نهاية كل فرع لا يقفز (ومعه حالة «لم يُنفَّذ فرع» إن أمكن)
        narrow_outcomes = []
        if may_skip:
            skipped = dict(self.narrowing[-1])
            if narrowings and len(narrowings) > len(branches):
                skipped.update(narrowings[len(branches)])
            narrow_outcomes.append(skipped)
        siblings = self.Siblings(self, may_skip)
        for index, stmts in enumerate(branches):
            siblings.begin()
            self.assigned = set(before)
            self.push_narrowing(narrowings[index] if narrowings else {})
            bindings = dict(self.error_bindings[-1])
            bindings.update(error_restrictions[index] if error_restrictions else {})
            self.error_bindings.append(bindings)
            try:
                self.analyze_block(stmts)
            finally:
                self.pop_narrowing()
                self.error_bindings.pop()
            siblings.end(not self.terminates(stmts))
            if not self.terminates(stmts):
                outcomes.append(self.assigned)
                narrow_outcomes.append(self.last_block_narrowing)
        siblings.done()
        if outcomes:
            self.assigned = set.intersection(*outcomes)
        if narrow_outcomes:
            common = {k: v for k, v in narrow_outcomes[0].items()
                      if all(o.get(k) == v for o in narrow_outcomes[1:])}
            self.narrowing[-1].update(common)
        # كل الفروع تخرج: ما بعدها لا يُنفَّذ، فلا معنى للتحذير فيه؛ تبقى حالة آخر فرع

    # ------------------------------------ 0.20.0 (البند 3): المُسنَد الذي لا يُقرأ

    def declare_read_check(self, name, node):
        """اسم عرّفه إسناد: يُسجَّل في الإطار الجاري ليُفحص أنه قُرئ قبل أن يُغلق."""
        if not self.decl_frames or not name or name == "_" or name.startswith("·"):
            return
        self.decl_frames[-1]["vars"].setdefault(name, node)

    def mark_read(self, name):
        """قراءة اسم: تُعلَّم في أقرب إطار يعرّفه، وفي reads_any لفحص المستوى الأعلى آخر البرنامج."""
        if self.no_read_mark:
            return
        self.reads_any.add(name)
        for frame in reversed(self.decl_frames):
            if name in frame["vars"]:
                frame["reads"].add(name)
                return

    def unread_error(self, name, node, in_library=False):
        key = (self.module.key if self.module is not None else None,
               getattr(node, "line", 0), getattr(node, "column", 0), name)
        if key in self.unread_reported:         # نسخة ثانية من جسم الدالة نفسها
            return
        self.unread_reported.add(key)
        near = suggest_similar(name, self.reads_any)
        # ملف المكتبة لا جمل تنفيذية في أعلاه، فلا «_ =» فيه: يُقرأ في إحدى دوالّه أو يُحذف
        hint = (f"did you mean '{near}'?" if near else
                "read it in one of this file's functions, or remove the line." if in_library else
                "read it, or drop the value with '_ = ...', or remove the line.")
        self.report(f"the variable '{name}' is assigned and never read", node,
                    hint=hint, length=len(name))

    def close_decl_frame(self, top_level=False):
        """نهاية دالة (أو وحدة): ما لم يُقرأ خطأ. وأسماء المستوى الأعلى تُؤجَّل لآخر البرنامج."""
        frame = self.decl_frames.pop()
        key = self.module.key if self.module is not None else None
        for name, node in frame["vars"].items():
            if name in frame["reads"]:
                continue
            if top_level:
                self.top_unread.append((key, name, node))
            else:
                self.unread_error(name, node)

    def check_top_unread(self):
        """المستوى الأعلى: الاسم يُقرأ في وحدة أخرى أو في دالة تُحلَّل بعدُ، فالفحص آخر البرنامج."""
        for key, name, node in self.top_unread:
            if name in self.reads_any:
                continue
            saved, self.module = self.module, self.contexts[key]["module"] if key in self.contexts else self.module
            try:
                self.unread_error(name, node, in_library=self.module is not None and not self.module.is_main)
            finally:
                self.module = saved

    def analyze_statement(self, node):
        """يفحص جملة واحدة ويلتقط أخطاءها كي يستمر الفحص بعدها."""
        try:
            if isinstance(node, PURE_EXPRESSION_NODES) or self.is_pure_builtin_call(node):
                self.warn(
                    "this expression does no work as a statement of its own",
                    node,
                    hint="use print(...) to show the value, or assign it to a variable.",
                )
            if getattr(node, "unchecked", None) is not None:
                # بلا_فحص قبل جملة إسناد إلى عنصر: كالصيغة داخل التعبير، في منطقة خطر وحدها
                self.require_unsafe("'unchecked' indexing", node, length=len("unchecked"))
                if not isinstance(node, (IndexAssignNode, AugAssignNode)):
                    self.raise_error("'unchecked' comes before an assignment to an item: unchecked container[index] = value", node,
                                     length=len("unchecked"))
            result = self.analyze(node)
            if is_fallible(result):
                self.fallible_misuse(node, result)
            if self.is_new_call(node):
                self.warn(
                    "the result of 'new' is dropped: the slot cannot be reached or freed after this line", node,
                    hint="assign the pointer to a variable: p = new(...)", length=len(node.name),
                )
            if isinstance(node, (AssignNode, ConstAssignNode)):
                self.assigned.add(node.var_name)
                self.annotate_variable(node)
            return result
        except CompilerError as e:
            self.errors.append(e)
            self.recover(node)
            if isinstance(node, (AssignNode, ConstAssignNode)):
                self.assigned.add(node.var_name)
            return None

    def annotate_variable(self, node):
        """الشجرة المنوَّعة: نوع المتغير بعد جملة الإسناد (يقرؤه المولّد لتعريف المتغير وتحويل القيمة)."""
        symbol = self.current_scope.lookup(node.var_name)
        if symbol is not None:
            node.sem_var_type = symbol.type

    def is_pure_builtin_call(self, node):
        if not isinstance(node, FuncCallNode):
            return False
        builtin = resolve_builtin(node.name, self.current_scope)
        return builtin is not None and builtin.pure

    def recover(self, node):
        """بعد فشل جملة: نعرّف ما كانت ستعرّفه بنوع UNKNOWN، فلا يُبلَّغ عنه خطأ آخر."""
        if isinstance(node, DestructureNode):
            for name, line, column in node.targets:         # n, err = f()  (0.22.1)
                if name != "_":
                    self.recover(AssignNode(name, None, line=line, column=column))
                    self.assigned.add(name)
        if isinstance(node, DeferNode):
            self.recover(node.stmt)
        if isinstance(node, (AssignNode, ConstAssignNode)):
            scope = self.current_scope
            known = scope.contains_locally(node.var_name) if self.current_func else scope.contains(node.var_name)
            if not known:
                self.current_scope.define(
                    node.var_name,
                    Symbol(node.var_name, UNKNOWN, is_const=isinstance(node, ConstAssignNode)),
                )

    # ------------------------------------------------- تحديد مواضع دقيقة في السطر

    def _line_text(self, node):
        line = getattr(node, "line", 0)
        if 1 <= line <= len(self.source_lines):
            return self.source_lines[line - 1]
        return ""

    def annotation_column(self, node, var_name, type_name):
        """عمود اسم النوع في:  الاسم النوع = ...  (أو None إن تعذر تحديده)."""
        if getattr(type_name, "column", 0):
            return type_name.column
        text = self._line_text(node)
        m = re.search(re.escape(var_name) + r"\s+" + re.escape(type_name), text)
        return (m.end() - len(type_name) + 1) if m else None

    def return_type_column(self, node):
        text = self._line_text(node)
        close = text.rfind(")")
        if close < 0:
            return None
        idx = text.find(node.return_type, close)
        return idx + 1 if idx >= 0 else None

    # ----------------------------------------------------------- أدوات الأسماء

    def visible_variable_names(self):
        names = []
        scope = self.current_scope
        while scope is not None:
            names.extend(scope.symbols.keys())
            scope = scope.parent
        return names

    def callable_names(self):
        """كل ما يُستدعى بأقواس: دوال الملف وهياكله، والمدمجات."""
        scope = self.current_scope
        names = list(scope.functions.keys()) + list(scope.structs.keys()) + \
            [name for name, builtin in BUILTINS.items() if not builtin.internal]
        if self.module is None:
            return names
        # في برنامج متعدد الملفات: أسماء هذا الملف (بلا بادئة وحدة) وما يستورده من أسماء علنية
        own_prefix = self.module.internal("")
        visible = [n[len(own_prefix):] for n in names if own_prefix and n.startswith(own_prefix)]
        visible += [n for n in names if "." not in n]
        for _node, imported, _alias in self.module.imports:
            visible += [n for n in imported.public_names() if imported.exports(n)]
        return visible

    def undefined_name_error(self, name, node, column=None):
        scope = self.current_scope
        length = len(name)

        if scope.contains_function(self.own_name(name)):
            return self.make_error(
                f"'{name}' is a function's name, not a variable", node,
                hint=f"to call the function write {name}(...) with the brackets and the arguments.",
                length=length, column=column,
            )
        if scope.contains_struct(self.own_name(name)):
            return self.make_error(
                f"'{name}' is a struct's name, not a variable", node,
                hint=f"to build a value of the struct write {name}(...).",
                length=length, column=column,
            )
        if self.module is not None and any(alias == name for _n, _m, alias in self.module.imports):
            return self.make_error(
                f"'{name}' is an imported module, not a value", node,
                hint=f"write what you want from it after the dot: {name}.name or {name}.function(...)",
                length=length, column=column,
            )
        if self.module is not None:
            found = {m.key: (m, alias) for _n, m, alias in self.module.imports if m.exports(name) or m.exports_constant(name)}
            if found:
                from .modules import owners_and_ways
                owners, ways = owners_and_ways(name, list(found.values()))
                return self.make_error(f"'{name}' belongs to the {owners}. write {ways}", node, length=length, column=column)
        # مع المتغيرات: دالة أو هيكل أو مدمجة تطابق الاسم بعد التطبيع (إطبع ← اطبع)
        wanted = normalize_name(name)
        same_callables = [c for c in self.callable_names() if normalize_name(c) == wanted]
        hint = self.other_module_hint(name, callable_wanted=False) or did_you_mean(
            name, self.visible_variable_names() + same_callables,
            extra="make sure the variable is defined (by assigning a value to it) before it is used, and that its name is spelled right.",
        )
        return self.make_error(
            f"the variable '{name}' is not defined in this scope", node,
            hint=hint, length=length, column=column,
        )

    def lookup_variable(self, name, node, column=None):
        self.mark_read(name)            # 0.20.0 (البند 3): قراءة الاسم (والكتابة لا تمرّ من هنا)
        symbol = self.current_scope.lookup(name)
        if not symbol:
            raise self.undefined_name_error(name, node, column)
        if self.current_func is not None and not self.current_scope.contains_locally(name):
            self.current_func["global_reads"].add(name)
        self.check_assigned(name, node)
        return symbol

    # ---------------------------------------------- الإسناد إلى اسم من المستوى الأعلى

    def assignment_symbol(self, name, node):
        """الرمز الذي سيُسند إليه، أو None إن كان الإسناد سينشئ متغيراً جديداً.

        0.20.0 (البند 1): لا متغيرات خارج الدوال، فما في المستوى الأعلى ثابت. الإسناد إليه داخل دالة
        يرجع رمزه ليقول المحلل «قيمة الثابت لا تتغير»، لا متغيراً محلياً يحجبه بصمت.
        """
        if self.current_func is None or self.current_scope.contains_locally(name):
            return self.current_scope.lookup(name)
        if self.main_scope.contains_locally(name):
            symbol = self.main_scope.lookup(name)
            if symbol is not None and symbol.is_const:
                return symbol
        # ثابت مستورد يُذكر باسمه (math.e مثلاً) يحجبه المحلي كما في 0.19: «e» اسم شائع لخطأ
        return None

    # ------------------------------------------------------ تحليل القيم والأنواع

    def analyze_value(self, node):
        """يحلل تعبيراً يجب أن ينتج قيمة (أي ليس استدعاء دالة من نوع فراغ)."""
        t = self.analyze(node)
        if is_fallible(t):
            self.fallible_misuse(node, t)
        if t == "void":
            name = node.name if isinstance(node, FuncCallNode) else "the function"
            if isinstance(node, FuncCallNode) and resolve_builtin(name, self.current_scope):
                self.raise_error(
                    f"'{name}' is a command, not a function that returns a value", node,
                    hint="use it as a statement of its own only.", length=len(name),
                )
            self.raise_error(
                f"the function '{name}' returns nothing, so there is no value to use",
                node,
                hint="call it as a statement of its own, or change its return type if you want to use its result.",
                length=len(name) if isinstance(node, FuncCallNode) else 1,
            )
        return t

    def fallible_misuse(self, node, t, left=None):
        """نداء قد يفشل، ولم يُكتب ما يحدث حينئذ (0.23.0): try يمرّره، وiferr: يعالجه، و_ = يهمله. left: ما قبل النداء في سطره."""
        named = isinstance(node, FuncCallNode)
        text = f"{NAME_DISPLAY.get(node.name, node.name).rsplit('.', 1)[-1]}(...)" if named else "f(...)"
        before = left if left is not None else ""
        after = f"{text} iferr:" if left == "return " else f"{before}{text} iferr:"
        self.raise_error(
            f"{repr(text) if named else 'this call'} may fail: write 'try' before it, or 'iferr:' after it", node,
            length=len(node.name.rsplit(".", 1)[-1]) if named else None,
            hint=f"{before}try {text}   passes the error to the caller.  {after}   and then a block handles it here, with the error in err."
                 + (f"  _ = {text}   drops it on purpose." if left is None else ""))

    def resolve_optional(self, type_name, inner_expr, node, column):
        """ن؟ (0.11.0، docs/design-0.11.md القسم 14): لأي نوع كامل يقبله التصميم."""
        inner = self.resolve_declared(inner_expr, node, column)
        bad = None
        if inner in ("void", "none", "allocator") or is_fallible(inner):
            bad = "it has no value that is or is not there" if inner == "void" else "is never optional"
        elif nullable_pointer(inner) or inner == C_STRING:
            bad = "a pointer accepts nil already: write it without the ?"
        elif isinstance(inner, tuple) and inner[0] in ("array", "slice"):
            # الهيكل والصف يكونان اختياريين منذ 0.14.0 (design-types-survey القرار 4)؛ المصفوفة والشريحة لا
            bad = "an array and a slice are never optional (use a list)"
        if bad:
            self.raise_error(f"the type '{type_name}' is not valid: '{inner_expr}' {bad}", node,
                             hint="T? is for a value type, a str, a container, a struct or a tuple: i64?  str?  list[str]?  Point?",
                             length=len(str(type_name)), column=column)
        return ("opt", inner)

    def resolve_declared(self, type_name, node, column=None):
        """
        يحوّل نوعاً مكتوباً في الكود إلى النوع الداخلي. النتيجة نوع كامل (عدد، قائمة[عدد]) أو
        مواصفة جزئية: ('kind', ...) لحاوية بلا نوع عناصر أو لاسم هيكل، وقد تقع داخل نوع حاوية
        (قائمة[نقطة]). انظر lang_types.spec_matches و is_concrete.
        """
        column = getattr(type_name, "column", None) or column
        args = getattr(type_name, "args", ())
        if not args and str(type_name) in self.current_type_params:
            # داخل نسخة: المعامل مربوط بنوعها الملموس؛ وفي التعريف يبقى مواصفةً
            return self.type_param_bindings.get(str(type_name), ("param", str(type_name)))
        if getattr(type_name, "fields", None) is not None:
            return self.resolve_tuple_type(type_name, node, column)
        if getattr(type_name, "optional", False):
            return self.resolve_optional(type_name, args[0], node, column)
        if getattr(type_name, "fallible", False):
            if not getattr(self, "allow_fallible_type", False):
                self.raise_error(
                    f"the type '{type_name}' is only a function's return type", node,
                    hint="the call takes the error out:  value i64 = try f()   or   value = f() iferr:  . write the type without the error.",
                    length=len(str(type_name)), column=column,
                )
            for error_name in getattr(type_name, "error_set", None) or ():
                if error_name not in lang_types.ERROR_NAMES:
                    self.raise_error(
                        f"the error '{error_name}' is not defined", node, length=len(str(type_name)), column=column,
                        hint=did_you_mean(error_name, lang_types.ERROR_NAMES,
                                          extra="define the program's errors in a block:  errors:  then one name per line"))
            self.allow_fallible_type = False
            try:
                inner = self.resolve_declared(args[0], node, column)
            finally:
                self.allow_fallible_type = True
            # معامل نوع بعد '!' يجوز (داله ف[ن](...) !ن): يكتمل لكل نسخة (design-generics 8)
            def open_type(t):
                return is_type_param(t) or lang_types.is_pending_generic(t) or isinstance(t, tuple) and any(open_type(x) for x in t[1:] if isinstance(x, tuple))
            pending = open_type(inner)
            if inner in ("error", ("opt", "error")):
                self.raise_error("a function does not return an error as its value: success and failure would look the same", node,
                                 hint="put it in a struct, or write  error?  alone.", length=len(str(type_name)), column=column)
            if inner in ("none", "error") or is_fallible(inner) or not (is_concrete(inner) or pending):
                self.raise_error(
                    f"the return type '{type_name}' is not valid", node,
                    hint="write the type of the value with the types inside it:  (i64, error?)   (list[str], error?)   (dynmap[str, i64], error?)",
                    length=len(str(type_name)), column=column,
                )
            return ("fallible", inner)
        if args:
            return self.resolve_container_type(type_name, node, column)
        if type_name == "c_str":
            return C_STRING
        if not args and type_name in lang_types.ENUMS and not self.current_scope.contains_struct(type_name):
            return ("enum", str(type_name))
        type_name_text = str(type_name)
        if type_name_text in lang_types.TYPE_ALIASES:
            type_name = lang_types.TYPE_ALIASES[type_name_text]
        elif type_name_text in lang_types.REMOVED_TYPE_NAMES:
            replacement = lang_types.REMOVED_TYPE_NAMES[type_name_text]
            line = getattr(type_name, "line", None) or getattr(node, "line", 0)
            col = column or getattr(node, "column", 0)
            self.report(
                f"the type '{type_name_text}' was removed: write its width, usually {replacement}", node,
                hint=f"integers come with their widths since 0.12.0: i8 i16 i32 i64, u8 ... u64, f32 f64. The common one is {replacement}.",
                length=len(type_name_text), column=column, fix=[(line, col, len(type_name_text), replacement)])
            type_name = replacement
        if type_name == "void":             # نوع إرجاع لم يُكتب (المحلل النحوي وحده يضعه؛ E0587 لمن يكتبه)
            return "void"
        if type_name in ARABIC_TYPES:
            internal = ARABIC_TYPES[type_name]
            if internal == "slice":
                self.raise_error(
                    "the type 'slice' needs its item type", node,
                    hint="write slice[i64] or slice[byte] or slice[StructName].", length=len(type_name), column=column,
                )
            if internal in ("dynlist", "dynmap"):
                self.raise_error(f"the type '{internal}' needs its item type", node, length=len(type_name), column=column,
                                 hint="write dynlist[i64] or dynmap[str, i64].")
            if internal in ("dict", "list", "array"):
                return ("kind", internal)
            if internal == "ptr":
                self.raise_error(
                    "the type 'pointer' needs its pointee type", node,
                    hint="write pointer[i64] or pointer[StructName].", length=len(type_name), column=column,
                )
            return internal
        if type_name in self.opaque_structs and type_name != self.opaque_pointee:
            self.opaque_by_value(type_name, node, column)
        if self.current_scope.contains_struct(type_name):
            # نوع الهيكل الكامل إن تحدد؛ وإلا (حقول بلا أنواع لم يُنشأ بعد) مواصفة بالاسم
            known = self.current_scope.get_struct(type_name)["type"]
            if known is None and type_name == self.defining_struct:
                return ("struct", type_name)        # الهيكل يذكر نفسه في نوع حقله (عبر قائمة أو قاموس)
            return known if known is not None else ("kind", "struct", type_name)
        if self.defining_struct is not None and type_name in self.forward_structs:
            return ("struct", type_name)            # هيكل معرَّف لاحقاً في المستوى الأعلى (إشارة متبادلة)
        candidates = list(ARABIC_TYPES.keys()) + list(self.current_scope.structs.keys())
        synonym = TYPE_SYNONYMS.get(type_name) or TYPE_SYNONYMS.get(type_name.lower())
        if synonym:
            hint = f"did you mean '{synonym}'?"
        else:
            hint = did_you_mean(
                type_name, candidates,
                extra="the available types: i64, f64 (and the other widths), str, char, bool, map, list, array, or the name of a defined struct.",
            )
        self.raise_error(f"unknown type '{type_name}'", node, hint=hint, length=len(type_name), column=column)

    def resolve_tuple_type(self, texpr, node, column):
        """
        (خارج عدد64, باقي عدد64): هيكل بلا اسم (0.14.0، design-types-survey القرارات 2–4). اسمه صيغته بالأنواع الداخلية
        المكتوبة بالعربية، فصفّان بالأسماء والأنواع نفسها بالترتيب نفسه نوع واحد في البرنامج كله (lang_types.TUPLES).
        """
        types = []
        for fname, ftexpr in zip(texpr.fields, texpr.args):
            self.element_context += 1
            try:
                t = self.resolve_declared(ftexpr, node)
            finally:
                self.element_context -= 1
            if t in ("void", "none") or not is_concrete(t) or is_fallible(t):
                self.raise_error(f"the type of the field '{fname}' in the tuple is not valid: '{ftexpr}'", node,
                                 length=len(str(ftexpr)), column=getattr(ftexpr, "column", column))
            types.append(t)
        return self.tuple_type(texpr.fields, types)

    def tuple_type(self, names, types):
        name = lang_types.tuple_name(names, types)
        if name not in lang_types.TUPLES:
            layout = (tuple(names), tuple(types))
            lang_types.TUPLES[name] = layout
            sdef = {"fields": [{"name": n, "type": t, "default": None, "node": None} for n, t in zip(*layout)],
                    "node": None, "nodes": [], "type": ("struct", name), "module": None, "tuple": True}
            SymbolTable.SHARED_STRUCTS[name] = sdef
            self.struct_table[name] = layout
        return ("struct", name)

    def analyze_tuple(self, node, expected):
        """قيمة صف (ا, ب) حيث يُنتظر صف: عدد العناصر عدد حقوله، وكل عنصر بنوع حقله."""
        names, types = lang_types.TUPLES[expected[1]]
        if len(node.elements) != len(names):
            self.raise_error(
                f"the tuple '{expected[1]}' has {len(names)} fields but the value holds {len(node.elements)}", node,
                hint=f"write a value for every field in order: ({', '.join(names)})", length=1)
        for element, fname, ftype in zip(node.elements, names, types):
            got = self.analyze_expected(element, value_type(ftype))
            self.check_assignable(value_type(ftype), got, element,
                                  f"the field '{fname}' in the tuple is of type '{type_to_arabic(ftype)}' but the value is of type '{type_to_arabic(got)}'")
        node.sem_type = expected
        return expected

    def visit_TupleNode(self, node):
        """(1, "a"): نوعه من عناصره، بلا أسماء (نموذج الذاكرة 3)."""
        types = [self.analyze_value(element) for element in node.elements]
        if UNKNOWN in types:
            return UNKNOWN
        for t, element in zip(types, node.elements):
            if t in ("none", "void") or is_fallible(t) or not is_concrete(t):
                self.raise_error("this item of the tuple has no type of its own", element,
                                 hint="give the tuple its type:  t (i64, str?) = (1, nil)")
        return self.tuple_type([str(i) for i in range(len(types))], types)

    def tuple_item(self, node, tuple_type):
        """t[0]: الرقم ثابت مكتوب، ويُفحص الآن. وتصير العقدة قراءة حقل، فلا يعرفها ما بعد المحلل إلا كذلك."""
        names, _types = lang_types.TUPLES[tuple_type[1]]
        index = node.index_expr
        if not isinstance(index, NumberNode):
            self.raise_error("a tuple's index is a number written in the program, like t[0]", index,
                             hint="its items may be of different types, so which one is read must be known. for a changing index use a list.")
        if not 0 <= index.value < len(names):
            self.raise_error(f"this tuple has {len(names)} items, from [0] to [{len(names) - 1}]", index)
        held = node.var_name
        if isinstance(held, str):
            held = VarNode(held, line=node.line, column=max(1, node.column - len(held)))
        line, column = node.line, node.column
        node.__dict__.clear()
        node.__class__ = GetFieldNode
        node.__init__(held, names[index.value], line=line, column=column)
        return self.analyze(node)

    # ------------------------------------------------------------- نداء قد يفشل: try وiferr (0.23.0)

    def visit_TryNode(self, node):
        """try f(): عند الفشل يخرج من هذه الدالة بالخطأ نفسه، فيجب أن ترجع error?."""
        t = self.analyze(node.call)
        func = self.current_func
        if t == UNKNOWN:
            return UNKNOWN
        if not is_fallible(t):
            self.raise_error(f"{self.describe_call(node.call)} does not fail, so it takes no 'try'", node, length=len("try"), hint="remove the word.")
        if func is None or not is_fallible(func["ret_type"]):
            name = NAME_DISPLAY.get(func["name"], func["name"]) if func is not None else None
            self.raise_error(
                f"'try' passes the error to the caller, and '{name}' returns no error" if name else "'try' is only inside a function that returns an error",
                node, length=len("try"),
                hint="write  error?  as the last return type of the function, or handle the error here with  iferr:")
        self.contribute_error(self.error_source(node.call), None, node.call)
        return t[1]

    def visit_ReadyNode(self, node):
        return node.sem_type

    def visit_IfErrNode(self, node):
        """
        x = f() iferr: كتلة. err في الكتلة وحدها. وكل طريق فيها يخرج، أو يعطي كل اسم على اليسار قيمة؛ ولا يُقرأ الاسم فيها قبل ذلك: عند الفشل لا
        قيمة له، ولا تُترك له قيمته القديمة بصمت.
        """
        names = [(n, line, column) for n, line, column in node.targets if n != "_"]
        try:
            t = self.analyze(node.call)
            if t != UNKNOWN and not is_fallible(t):
                self.raise_error(f"{self.describe_call(node.call)} does not fail, so it takes no 'iferr'", node.call, hint="remove the block.")
            inner = t[1] if t != UNKNOWN else UNKNOWN
            parts = self.iferr_parts(node, inner)
            declared = self.resolve_declared(node.expected_type, node) if node.expected_type is not None else None
            if self.current_scope.lookup("err") is not None:
                nested = getattr(self, "iferr_depth", 0) > 0
                self.raise_error(
                    "an 'iferr' inside the block of another: 'err' would name two errors" if nested else
                    "'err' is a name in this function, and 'iferr' gives it to the error", node, length=1,
                    hint="put the inner call in a function of its own, or pass its error on with 'try'." if nested else "give your variable another name.")
        except CompilerError as e:
            self.errors.append(e)
            inner, parts, declared = UNKNOWN, [(None, target, UNKNOWN) for target in node.targets], None
        before = set(self.assigned)
        for _part, (name, line, column), ptype in parts:
            if name == "_":
                continue
            at = VarNode(name, line=line, column=column)
            if self.assignment_symbol(name, at) is None:       # نوعه يُعرف قبل الكتلة: فيها يأخذ قيمته البديلة
                self.warn_type_name(name, at, "the variable")
                symbol = Symbol(name, declared if declared is not None else ptype)
                symbol.def_line, symbol.def_node = line, at
                self.current_scope.define(name, symbol)
                if inner != UNKNOWN:
                    self.declare_read_check(name, at)
        node.sem_expanded, good = [], []
        for part, (name, line, column), ptype in parts:
            assign = None
            if name != "_":
                ready = ReadyNode(origin=OriginLink(node.call), line=line, column=column)
                ready.sem_type = ptype
                assign = AssignNode(name, ready, line=line, column=column)
                good.append(assign)
            node.sem_expanded.append((part, assign))
        siblings = self.Siblings(self, False)
        # طريق النجاح أولاً: نوع الاسم المكتوب والقيمة يُفحصان به
        siblings.begin()
        for assign in good:
            self.analyze_statement(assign)
        siblings.end(True)
        fine = set(self.assigned)
        siblings.begin()
        self.assigned = before - {n for n, _l, _c in names}
        self.no_value = getattr(self, "no_value", ()) + (frozenset(n for n, _l, _c in names),)
        outer, self.current_scope = self.current_scope, SymbolTable(parent=self.current_scope)
        self.current_scope.define("err", Symbol("err", "error", is_const=True))
        self.current_scope.bindings_only = True
        self.assigned.add("err")
        bindings = dict(self.error_bindings[-1])
        bindings["err"] = (self.error_source(node.call) if inner != UNKNOWN else ("unknown",), None, self.describe_call(node.call))
        self.error_bindings.append(bindings)
        self.iferr_depth = getattr(self, "iferr_depth", 0) + 1
        self.push_narrowing({})
        try:
            self.analyze_block(node.body)
        finally:
            self.pop_narrowing()
            self.iferr_depth -= 1
            self.error_bindings.pop()
            self.current_scope, self.no_value = outer, self.no_value[:-1]
        leaves = self.terminates(node.body)
        siblings.end(not leaves)
        siblings.done()
        left = [n for n, _l, _c in names if n not in self.assigned]
        if left and not leaves:
            self.report(
                f"the 'iferr' block may end with no value in '{left[0]}'", node, length=1,
                hint=f"on every path in it, give '{left[0]}' a value, or leave with return, skip or stop. to pass the error on, 'try' alone is enough.")
        self.assigned = fine if leaves or left else fine & (self.assigned | {"err"})
        self.assigned.discard("err")
        return None

    def iferr_parts(self, node, inner):
        """[(رقم الحقل في الصف أو None، الهدف، نوعه)]"""
        if not node.targets:
            return []
        if inner == UNKNOWN:
            return [(None, target, UNKNOWN) for target in node.targets]
        if inner == "void":
            if [n for n, _l, _c in node.targets] == ["_"]:
                return []
            self.raise_error(f"{self.describe_call(node.call)} returns an error alone, so there is no value for '{node.targets[0][0]}'", node.call,
                             hint="write the call alone on the line:  f() iferr:")
        if len(node.targets) == 1:
            return [(None, node.targets[0], inner)]
        if not lang_types.is_tuple(inner) or len(lang_types.TUPLES[inner[1]][0]) != len(node.targets):
            count = len(lang_types.TUPLES[inner[1]][0]) if lang_types.is_tuple(inner) else 1
            self.raise_error(f"{self.describe_call(node.call)} gives {noun_phrase(count, 'value')}, and {noun_phrase(len(node.targets), 'name')} are written for it", node,
                             length=1, hint="the error is not one of them: it is  err  inside the block.")
        return list(zip(range(len(node.targets)), node.targets, lang_types.TUPLES[inner[1]][1]))

    def visit_DestructureNode(self, node):
        """خ, ب = قسم(7, 2): الصف في متغير مخفي، ثم إسناد عادي لكل اسم من حقله (والمولّد يُنفّذ sem_expanded)."""
        hidden = f"·row{node.line}_{node.column}"
        probe = self.analyze(node.value_expr)
        if is_fallible(probe):
            if [name for name, _l, _c in node.targets] == ["_"]:
                node.sem_expanded, node.sem_dropped = [], True      # «_ = f()»: الخطأ والقيمة يُهملان قصداً
                return None
            self.fallible_misuse(node.value_expr, probe, "".join(f"{name}, " for name, _l, _c in node.targets[:-1])[:-2] + (" = " if len(node.targets) > 1 else ""))
        holder = AssignNode(hidden, node.value_expr, line=node.line, column=node.column)
        self.analyze_statement(holder)
        symbol = self.current_scope.lookup(hidden)
        value_t = symbol.type if symbol is not None else UNKNOWN
        if value_t == UNKNOWN:
            node.sem_expanded = [holder]
            self.recover(node)
            return None
        if not lang_types.is_tuple(value_t):
            if len(node.targets) == 1 and node.targets[0][0] == "_" \
                    and value_t in ("error", ("opt", "error")):
                # 0.19.0: «_ = err» إهمال صريح لخطأ في يدك (وتحليله أعلاه قرأه فأغلق تعليقه)
                node.sem_expanded = []
                return None
            if len(node.targets) == 1 and node.targets[0][0] == "_":
                # 0.20.0 (قرار المالك 6، البند 3): «_ = أي قيمة» إهمال صريح. القيمة تُحسب
                # (فالنداء يعمل)، وتبقى في متغير مخفي لا يُقرأ، والذاكرة تُفحص كأي متغير.
                node.sem_expanded = [holder]
                return None
            self.raise_error(
                f"destructuring is for a tuple, and the value is of type '{type_to_arabic(value_t)}'", node.value_expr,
                hint="q, r = f() where f returns a tuple:  func f() (quotient i64, rest i64):")
        names, _types = lang_types.TUPLES[value_t[1]]
        if len(node.targets) != len(names):
            self.raise_error(
                f"the destructuring has {len(node.targets)} names and the tuple '{value_t[1]}' has {len(names)} fields", node,
                hint=f"a name for every field in order ({', '.join(names)}), and _ for a field you do not want.", length=1)
        expanded = [holder]
        for (target, line, column), fname in zip(node.targets, names):
            if target == "_":
                continue
            assign = AssignNode(target, GetFieldNode(VarNode(hidden, line=line, column=column), fname,
                                                     line=line, column=column), line=line, column=column)
            self.analyze_statement(assign)
            expanded.append(assign)
        node.sem_expanded = expanded
        return None

    def resolve_function_type(self, texpr, node, column):
        """داله(عدد, نص) كسر: نوع مؤشر دالة. المعاملات أنواع قيم كاملة، والإرجاع مثلها أو فراغ."""
        *params, ret = texpr.args
        resolved = []
        for p in params:
            t = self.resolve_declared(p, node)
            if t in ("void", "none") or not is_concrete(t):
                self.raise_error(f"the type of the parameter '{p}' in '{texpr}' is not valid", node,
                                 hint="a function's parameter types are complete: i64, list[str], StructName...",
                                 length=len(str(p)), column=getattr(p, "column", column))
            resolved.append(t)
        # الإرجاع قد يكون !ن (0.14.0، design-0.11 القسم 2.5): الاستدعاء عبره ناتجه !ن يُعالَج بـ جرّب أو والا. والمجموعة
        # المكتوبة (!{ا} ن) تُقبل للتوثيق ولا يُفحص احتواؤها بعد: الاستدعاء عبر المؤشر مجموعته مفتوحة
        saved = getattr(self, "allow_fallible_type", False)
        self.allow_fallible_type = True
        try:
            r = self.resolve_declared(ret, node)
        finally:
            self.allow_fallible_type = saved
        if r == "none" or not is_concrete(r) or (is_fallible(r) and not is_concrete(r[1])):
            self.raise_error(f"the return type '{ret}' in '{texpr}' is not valid", node,
                             hint="a complete return type, or none for a function that returns nothing.",
                             length=len(str(ret)), column=getattr(ret, "column", column))
        return ("func", tuple(resolved), r)

    def resolve_container_type(self, texpr, node, column):
        """قائمة[نوع]، قاموس[نوع_المفتاح, نوع_القيمة]، مصفوفة[نوع, الحجم]."""
        if getattr(texpr, "function", False):
            return self.resolve_function_type(texpr, node, column)
        base = texpr.base
        # نوع معمَّم مكتوب في موضع نوع (0.16.0): زوج[نص, عدد64] و نتيجة[ن] في توقيع أو حقل أو تصريح
        if base in self.generic_struct_templates or base in self.generic_enum_templates:
            return self.resolve_generic_type(texpr, base, node, column)
        kind = ARABIC_TYPES.get(base)
        if kind in ("dynlist", "dynmap"):       # النوع الثابت المقابل بوسمه
            inner = TypeExpr(base[3:], args=texpr.args, line=texpr.line, column=texpr.column)
            return lang_types.dynamic_of(self.resolve_container_type(inner, node, column))
        forms = {"list": "list[item_type]", "dict": "map[key_type, value_type]",
                 "array": "array[item_type, size]", "ptr": "pointer[pointee_type]",
                 "slice": "slice[item_type]"}
        if kind not in forms:
            self.raise_error(
                f"the type '{base}' does not take item types in brackets", node,
                hint=did_you_mean(
                    base, [name for name, internal in ARABIC_TYPES.items() if internal in forms],
                    extra="the brackets are for containers and pointers only: list[i64] map[str, i64] array[i64, 3] pointer[i64]",
                ),
                length=len(base), column=column,
            )

        def bad_form():
            self.raise_error(
                f"the form of the type '{texpr}' is not correct", node,
                hint=f"the form is: {forms[kind]}", length=len(base), column=column,
            )

        def element(arg):
            if isinstance(arg, int):
                bad_form()
            t = self.resolve_declared(arg, node)
            if t in ("void", "none"):
                self.raise_error(
                    f"the items of '{base}' cannot be of type '{arg}'", node,
                    length=len(arg), column=getattr(arg, "column", column),
                )
            return t

        args = texpr.args
        if kind == "ptr":
            if len(args) != 1 or isinstance(args[0], int):
                bad_form()
            arg = args[0]
            self.element_context += 1
            self.opaque_pointee = getattr(arg, "base", None) if not getattr(arg, "args", ()) else None
            try:
                pointee = self.resolve_declared(arg, node)
            finally:
                self.element_context -= 1
                self.opaque_pointee = None
            arg_column = getattr(arg, "column", column)
            if pointee in ("void", "none"):
                self.raise_error(
                    f"cannot make a pointer to '{arg}'", node, length=len(str(arg)), column=arg_column,
                )
            # داخل تعريف معمَّم: مؤشر[كومة[ن]] و مؤشر[ن] يكتملان عند النسخ (0.17.0)
            if not is_concrete(pointee) and self.current_type_params \
                    and (is_type_param(pointee) or lang_types.is_pending_generic(pointee)):
                return ("ptr", pointee)
            if not is_concrete(pointee):
                if is_kind_spec(pointee) and pointee[1] == "struct":
                    hint = (f"the struct '{pointee[2]}' is defined with fields that have no types, so its type is not settled yet; "
                            "write its fields' types (or run --fix).")
                else:
                    hint = "write the item type, like: pointer[list[i64]]"
                self.raise_error(
                    f"the pointee's type is not fully specified: '{arg}'", node,
                    hint=hint, length=len(str(arg)), column=arg_column,
                )
            return ("ptr", pointee)
        if kind == "slice":
            if len(args) != 1 or isinstance(args[0], int):
                bad_form()
            self.element_context += 1
            try:
                elem = element(args[0])
            finally:
                self.element_context -= 1
            self.require_raw_element(elem, node, f"the items of '{texpr}'", column=getattr(args[0], "column", column))
            return ("slice", elem)
        if kind == "list":
            if len(args) != 1:
                bad_form()
            return ("list", element(args[0]))
        if kind == "dict":
            if len(args) != 2:
                bad_form()
            key, value = element(args[0]), element(args[1])
            # داخل تعريف معمَّم: قاموس[ن, منطقي] يُفحص مفتاحه عند النسخ بنوع ملموس (0.17.0)،
            # والقيد [ن يحقق قابل_للتجزئة] هو ما يضمنه عند التعريف
            if (is_type_param(key) or lang_types.is_pending_generic(key)) and self.current_type_params:
                return ("dict", key, value)
            if not is_dict_key(key):
                self.raise_error(
                    f"the key type '{args[0]}' is not supported in maps", node,
                    hint="the supported keys are: str, the integers with their widths (i64, u8...), char, bool and an enum; and a struct, a tuple or an enum with fields when every field is one of these (its hash and equality are derived field by field).",
                    length=len(args[0]), column=getattr(args[0], "column", column),
                )
            return ("dict", key, value)
        if len(args) != 2 or not isinstance(args[1], int) or isinstance(args[0], int):
            bad_form()
        if args[1] < 1:
            self.raise_error(
                "an array's size must be 1 or more", node, length=len(base), column=column,
            )
        return ("array", element(args[0]), args[1])

    def matches_kind(self, spec, actual):
        return spec_matches(spec, actual)

    def try_resolve_declared(self, type_name, node, column=None):
        """
        يرجع (النوع، None) أو (None، الخطأ) دون رفعه: القيمة تُحلَّل أولاً (ليُبلَّغ خطؤها قبل خطأ
        النوع كما كان)، لكن النوع المصرّح به يلزم قبلها ليُعطى للقوائم والقواميس الحرفية.
        """
        try:
            return self.resolve_declared(type_name, node, column), None
        except CompilerError as e:
            return None, e

    # ------------------------------------- القوائم والقواميس الحرفية والنوع المتوقع

    def accepts_number(self, arg, found, want):
        """
        وسيط مدمجة من النوع found حيث تنتظر want: نفسه، أو يتسع فيه بالتوسيع الآمن (يُعلَّق sem_cast فيحوّله المولّد)،
        أو حرفية تتكيف. وفي الترحيل المؤقت: الصحيح حيث يُنتظر كسر64 كما كان.
        """
        if found == want or found == UNKNOWN:
            return True
        if self.literal_value(arg) is not None and self.adapt_literal(arg, want):
            return True
        if widens(found, want):
            arg.sem_cast = want
            return True
        return False

    @staticmethod
    def literal_value(expr):
        """قيمة حرفية عددية (5، 2.5، -3) أو None: ما يتكيف مع النوع المطلوب (design-numerics القسم 2.3)."""
        if isinstance(expr, (NumberNode, FloatNode)):
            return expr.value
        if isinstance(expr, UnaryOpNode) and expr.op == "-" and isinstance(expr.expr, (NumberNode, FloatNode)):
            return -expr.expr.value
        return None

    def literal_fits(self, expr, target):
        """هل تتكيف الحرفية مع النوع بلا خطأ؟ الصحيحة مع كل عدد في مداه، والكسرية مع الكسر وحده."""
        value = self.literal_value(expr)
        if value is None or target not in lang_types.NUMERIC_INFO:
            return False
        if lang_types.is_float_type(target):
            return True
        if isinstance(value, float):
            return False
        low, high = lang_types.int_bounds(target)
        return low <= value <= high

    def adapt_literal(self, expr, target):
        """
        الحرفية العددية تأخذ النوع العددي المطلوب وتُفحص سعته عند الترجمة (E0457)؛ والكسرية حيث يُطلب صحيح E0464.
        يرجع النوع، أو None إن لم تكن حرفية أو لم يكن الهدف عدداً.
        """
        value = self.literal_value(expr)
        if value is None or target not in lang_types.NUMERIC_INFO:
            return None
        if isinstance(value, float) and lang_types.is_integer(target):
            self.raise_error(f"the fraction literal {value} where an integer '{type_to_arabic(target)}' is expected", expr,
                             hint="write an integer, or convert with a rounding: math.round(...)")
        if lang_types.is_integer(target):
            low, high = lang_types.int_bounds(target)
            if not low <= value <= high:
                self.raise_error(f"the literal {value} is outside the range of '{type_to_arabic(target)}' ({low} to {high})", expr,
                                 hint="pick a wider type, or write a value inside the range.")
            value = int(value)
        else:
            value = float(value)
            if target == "f32" and abs(value) > 3.4028234663852886e38 and value != float("inf"):
                low, high = "-3.4028235e38", "3.4028235e38"
                self.raise_error(f"the literal {value} is outside the range of '{type_to_arabic(target)}' ({low} to {high})", expr,
                                 hint="pick f64, or write a value inside the range.")
        expr.sem_const = (target, value)
        expr.sem_type = target
        return target

    def analyze_expected(self, expr, expected, allow=False):
        """
        يحلل تعبيراً يُنتظر منه نوع معيّن (من تصريح، أو نوع متغير موجود، أو معامل، أو نوع إرجاع).
        القائمة أو القاموس الحرفي يأخذ نوعه من المتوقع: [] و {} بلا عناصر، والأعداد الصحيحة حيث
        يُنتظر كسر، والقائمة الحرفية حيث تُنتظر مصفوفة. بقية التعابير تُحلَّل كالمعتاد.
        """
        member = self.bare_generic_member(expr, expected)
        if member is not None:
            return member
        if isinstance(expr, (CallExprNode, FuncCallNode)):
            expr.sem_wanted = expected             # Result.ok(5) حيث يُنتظر Result[i64, str]: معاملات النوع من مكانه (0.23.0)
        if isinstance(expected, tuple) and expected and not is_kind_spec(expected):
            if isinstance(expr, ListNode) and expected[0] in ("list", "array"):
                expr.sem_type = self.check_literal_allocation(expr, self.list_literal(expr, expected))
                return expr.sem_type
            if isinstance(expr, DictNode) and expected[0] == "dict":
                expr.sem_type = self.check_literal_allocation(expr, self.dict_literal(expr, expected))
                return expr.sem_type
            if isinstance(expr, TupleNode) and lang_types.is_tuple(expected):
                return self.analyze_tuple(expr, expected)
            if expected[0] == "ptr" and self.is_new_call(expr):
                result = self.analyze_new(expr, expected[1])
                if result != UNKNOWN:
                    expr.sem_type = result
                return result
        expected_base = expected[1] if isinstance(expected, tuple) and (is_optional(expected) or is_fallible(expected)) \
            else expected
        if isinstance(expr, TupleNode) and lang_types.is_tuple(expected_base):
            return self.analyze_tuple(expr, expected_base)
        if expected_base in lang_types.NUMERIC_INFO and self.literal_value(expr) is not None:
            adapted = self.adapt_literal(expr, expected_base)
            if adapted is not None:
                return adapted
        return self.analyze(expr) if allow else self.analyze_value(expr)

    @staticmethod
    def is_empty_literal(expr):
        return (isinstance(expr, ListNode) and not expr.elements) or (isinstance(expr, DictNode) and not expr.keys)

    def empty_literal_type(self, node, expected, default, what):
        """نوع قائمة/قاموس حرفي بلا عناصر: من السياق إن حدّده كاملاً، وإلا النوع القديم مع تحذير."""
        if expected is not None and expected[0] != "array":
            if is_concrete(expected):
                return expected
            self.raise_error(
                f"cannot build {what} of type '{type_to_arabic(expected)}': the item type is not fully specified",
                node,
                hint="the type holds a struct whose fields have no types, so its type is not settled yet; write its fields' types in its definition (or run --fix).",
            )
        example = "name list[str] = []" if default[0] == "list" else "name map[str, f64] = {}"
        self.removed_form(f"{what} with no item type", node, hint=f"give the type at the definition, like: {example}")
        self.fixes.append({"module": self.module.key if self.module is not None else None, "line": node.line, "kind": "empty", "name": None, "type": type_to_source(default)})
        return default

    def widen(self, types, spec):
        """
        عناصر عددية تتوسّع كلها بأمان إلى النوع المنتظر تُعدّ منه (عدد32 في قائمة[عدد64]، كسر32 في قائمة[كسر64]؛ والحرفية
        تكيّفت قبلها: 1 ← 1.0). والمتغير الصحيح لا يصير كسراً ضمناً (lang_types.widens، design-numerics القسم 4.1).
        """
        known = [t for t in types if t != UNKNOWN]
        return spec in lang_types.NUMERIC_INFO and bool(known) and all(lang_types.widens(t, spec) for t in known)

    def dynamic_literal(self, node, expected, base, read):
        """نوع dynlist(...) أو dynmap(...): من عناصرها، أو مما كُتب بين القوسين المربعين، أو من مكانها إن كانت فارغة."""
        name = "dyn" + base
        if node.types:
            try:
                written = self.resolve_declared(TypeExpr(name, args=node.types, line=node.line, column=node.column), node, node.column)
            except CompilerError:
                if expected is None or not is_concrete(expected):
                    raise
                written = expected      # dynlist[pointer[branch]]() في حقل من branch: نوعه يكتمل بعد حقوله
            # حقل من نوع هيكله نفسه: kids dynlist[node] = dynlist[node]()؛ نوع الحقل يكمل ما لم يكتمل بعد
            if is_concrete(written) or expected is None or not is_concrete(expected):
                expected = written
        elif isinstance(expected, tuple) and expected[0] != ("list" if base == "list" else "dict"):
            expected = None
        if not node.values if base == "map" else not node.elements:
            if expected is None or not is_concrete(expected):
                self.raise_error(f"an empty '{name}' needs its type", node, length=len(name),
                                 hint="write  dynlist[str]()   or   dynmap[str, i64]()")
            return lang_types.dynamic_of(expected)
        node.dynamic = False
        try:
            t = read(node, lang_types.fixed_of(expected) if expected is not None else None)
        finally:
            node.dynamic = True
        return lang_types.dynamic_of(t)

    def list_literal(self, node, expected=None):
        if node.dynamic:
            return self.dynamic_literal(node, expected, "list", self.list_literal)
        if expected is not None:
            expected = lang_types.fixed_of(expected)
        elem_spec = expected[1] if expected else None
        if not node.elements and (expected is None or expected[0] == "list"):
            list_type = self.empty_literal_type(node, expected, ("list", "int"), "an empty list")
            return list_type

        elem_types = [self.analyze_expected(e, elem_spec) for e in node.elements]
        as_array = expected is not None and expected[0] == "array"
        if is_optional(elem_spec) and is_concrete(elem_spec):
            first_t = self.optional_elements(elem_types, node.elements, elem_spec, "the list")
        elif self.widen(elem_types, elem_spec):
            first_t = elem_spec
        else:
            first_t = self._unify_element_types(elem_types, node, "the array" if as_array else "the list")
        if as_array:
            if len(node.elements) != expected[2]:
                got = noun_phrase(len(node.elements), "item") \
                    if node.elements else "no items"
                self.raise_error(
                    f"the array is declared with size {expected[2]} but the value holds {got}", node,
                    hint="how many items are in the brackets must equal the size written in the type.",
                )
            list_type = ("array", first_t, len(node.elements))
        else:
            list_type = ("list", first_t)
        return list_type

    def dict_literal(self, node, expected=None):
        if node.dynamic:
            return self.dynamic_literal(node, expected, "map", self.dict_literal)
        if expected is not None:
            expected = lang_types.fixed_of(expected)
        if not node.keys:
            dict_type = self.empty_literal_type(node, expected, ("dict", "str", "int"), "an empty map")
            return dict_type

        key_spec, val_spec = (expected[1], expected[2]) if expected else (None, None)
        key_types = [self.analyze_expected(k, key_spec) for k in node.keys]
        val_types = [self.analyze_expected(v, val_spec) for v in node.values]
        first_k = self._unify_element_types(key_types, node, "the map's keys")
        if is_optional(val_spec) and is_concrete(val_spec):
            first_v = self.optional_elements(val_types, node.values, val_spec, "the map's values")
        elif self.widen(val_types, val_spec):
            first_v = val_spec
        else:
            first_v = self._unify_element_types(val_types, node, "the map's values")

        if first_k != UNKNOWN and not is_dict_key(first_k):
            bad_key = next(k for k in node.keys)
            self.raise_error(
                f"the key type '{type_to_arabic(first_k)}' is not supported in maps",
                bad_key,
                hint="the supported keys are: str, the integers with their widths (i64, u8...), char, bool and an enum; and a struct, a tuple or an enum with fields when every field is one of these (its hash and equality are derived field by field).",
            )

        seen = {}
        for k in node.keys:
            if isinstance(k, (StringNode, NumberNode, CharNode, BoolNode)):
                key_id = (type(k).__name__, k.value)
                if key_id in seen:
                    self.warn(
                        f"the key {k.value!r} is repeated in the map",
                        k,
                        hint="only the last value for this key will be kept.",
                    )
                seen[key_id] = True
        dict_type = ("dict", first_k, first_v)
        return dict_type

    def apply_declared(self, declared, val_type, node, what="the assigned value"):
        """يتحقق من مطابقة قيمة للنوع المعلن ويرجع نوع المتغير الناتج."""
        if val_type == UNKNOWN:
            return declared if isinstance(declared, str) else UNKNOWN
        if is_optional(declared):
            if is_assignable(declared, val_type) or spec_matches(declared, val_type):
                return declared
            self.raise_error(
                f"the type of {what} '{type_to_arabic(val_type)}' does not match the declared type '{type_to_arabic(declared)}'",
                node, hint=self.optional_hint(val_type),
            )
        if isinstance(declared, tuple):  # حاوية بنوع عناصرها، أو مواصفة جزئية
            if is_concrete(declared) and lang_types.settles(declared, val_type):
                return declared             # ديناميكي نُقل إلى متغير ثابت النوع
            if not self.matches_kind(declared, val_type):
                self.raise_error(
                    f"the type of {what} '{type_to_arabic(val_type)}' does not match the declared type '{type_to_arabic(declared)}'",
                    node, hint=self.struct_mismatch_hint(declared, val_type) or self.pointer_mismatch_hint(declared, val_type),
                )
            return declared if is_pointer(declared) else val_type      # لاشيء في مؤشر: النوع هو المصرّح به
        if declared == val_type:
            return declared
        if is_numeric(declared) and is_assignable(declared, val_type):
            return declared                     # التوسيع الآمن الضمني (design-numerics القسم 4.1)
        if declared == "rawptr" and val_type == "none":
            return declared
        if is_numeric(declared) and is_numeric(val_type) and not (
                lang_types.is_float_type(val_type) and lang_types.is_integer(declared)):
            self.raise_error(
                f"'{type_to_arabic(val_type)}' is not assigned to '{type_to_arabic(declared)}' implicitly: the value may not fit", node,
                hint=f"narrowing is explicit and its range is checked: {type_to_arabic(declared)}(value)")
        hint = self.optional_hint(val_type, declared)
        if declared == "int" and val_type == "float":
            hint = "there is no automatic conversion from a fraction to an integer."
        elif declared in ("void", "none"):
            hint = "a variable of this type cannot be made."
        self.raise_error(
            f"the type of {what} '{type_to_arabic(val_type)}' does not match the declared type '{type_to_arabic(declared)}'",
            node, hint=hint,
        )

    @staticmethod
    def none_typed_hint(holder, val_type):
        """
        موضع بدأ بـ لاشيء بلا نوع (فنوعه «لاشيء») ثم أُسندت إليه قيمة من نوع آخر: التلميح يقترح
        التصريح بالنوع بالصيغة التي تناسب الموضع (متغير، قائمة، قاموس، حقل هيكل).
        """
        wanted = type_to_source(val_type) or "the type"
        if holder and holder[0] == "list":
            return f"declare the list's item type when it is defined, like: name list[{wanted}] = [nil]"
        if holder and holder[0] == "dict":
            key = type_to_source(holder[1]) or "str"
            return f"declare the map's value type when it is defined, like: name map[{key}, {wanted}] = {{...}}"
        if holder and holder[0] == "field":
            return f"write the field's type in the struct's definition, like: {holder[1]} {wanted} = nil"
        return f"declare the type when the variable is defined, like: name {wanted} = nil"

    @staticmethod
    def optional_hint(val_type, target=None):
        """تلميح القيمة الاختيارية حيث يُنتظر غير اختياري، ولاشيء حيث لا يُقبل (القسم 14.5)."""
        if val_type == "none" and target is not None and not is_optional(target):
            source = type_to_source(target)
            return (f"nil is never of the type '{type_to_arabic(target)}': write the optional type '{source}?'"
                    if source else "nil is for an optional type only (T?).")
        if is_optional(val_type):
            return ("the value may be nil: check it first with  if x != nil:  (inside the block it has its own "
                    "type), or give it a value before using it")
        return None

    def check_assignable(self, target, val_type, node, message, hint=None, holder=None):
        if is_assignable(target, val_type):
            return
        if hint is None:
            hint = self.optional_hint(val_type, target)
        if hint is None and target == "none" and is_pointer(val_type):
            hint = self.none_typed_hint(holder, val_type)
        if hint is None:
            hint = self.struct_mismatch_hint(target, val_type) or self.pointer_mismatch_hint(target, val_type)
        if hint is None:
            if target == "int" and val_type == "float":
                hint = "there is no automatic conversion from a fraction to an integer."
            elif target == "none":
                hint = "this variable was made with the value nil; start it with a value of its real type."
            elif is_numeric(target) and val_type == "str":
                hint = "strings are not turned into numbers on their own."
        self.raise_error(message, node, hint=hint)

    # ------------------------------------------------------------- القيم الأولية

    def visit_NumberNode(self, node):
        if node.value > 9223372036854775807:
            self.raise_error(
                "the number is too large", node,
                hint="the largest supported integer is 9223372036854775807 (64 bits).",
                length=len(str(node.value)),
            )
        return "int"

    def visit_FloatNode(self, node):
        return "float"

    def visit_StringNode(self, node):
        return "str"

    def visit_CharNode(self, node):
        return "char"

    def visit_BoolNode(self, node):
        return "bool"

    def visit_NoneNode(self, node):
        return "none"

    def visit_VarNode(self, node):
        key = getattr(node, "module_key", None)
        if key is not None:             # وحدة.ثابت (حلّه محمِّل الوحدات إلى ثابت علني في تلك الوحدة)
            symbol = self.module_constant(key, node.name, node)
            if symbol is None:
                self.raise_error(f"the constant '{node.name}' is not defined in its module", node, length=len(node.name))
            return symbol.type
        if node.name in ALLOCATOR_CONSTANTS and self.current_scope.lookup(node.name) is None:
            # النظام والافتراضي: مخصصان مدمجان (اسم يعرّفه البرنامج يحجبهما)
            node.sem_allocator_const = node.name
            if node.name == "default":
                self.no_default_error("'default' is named", node, hint="pass an explicit allocator (a parameter, or system, or an arena).",
                                      length=len(node.name))
            return "allocator"
        if self.current_scope.lookup(node.name) is None and self.current_scope.contains_function(self.own_name(node.name)):
            node.name = self.own_name(node.name)
            return self.function_value(node)
        symbol = self.lookup_variable(node.name, node)
        if is_optional(symbol.type):
            narrowed = self.narrowed_type(node.name)
            if narrowed is not None:
                node.sem_unwrap = True          # المولّد يأخذ القيمة الداخلية (القسم 14.1)
                return narrowed
        return symbol.type

    def visit_DefaultAllocatorNode(self, node):
        return "allocator"

    # ---------------------------------------------------------------- بلا_افتراضي
    def no_default(self):
        """هل الوحدة الجارية في وضع بلا_افتراضي؟"""
        key = self.module.key if self.module is not None else None
        if key in self.no_default_keys:
            return True
        return self.no_default_flag and not (self.module is not None and self.module.is_std)

    def no_default_error(self, what, node, hint, length=None):
        if self.no_default():
            self.raise_error(f"{what}: the unit is in no_default mode (nothing allocates from the default allocator)", node,
                             hint=hint, length=length)

    @staticmethod
    def constant_text(node):
        """هل الدمج كله نصوص حرفية (يُطوى وقت الترجمة، القرار 2)؟"""
        if isinstance(node, StringNode):
            return True
        return (isinstance(node, BinaryOpNode) and node.op == "+"
                and SemanticAnalyzer.constant_text(node.left) and SemanticAnalyzer.constant_text(node.right))

    def visit_NoDefaultNode(self, node):
        if id(node) not in self.no_default_headers:
            self.raise_error("'no_default' is a header written at the top of the file before any statement", node,
                             hint="move it to the first line of the file (after the comments).", length=len("no_default"))
        return None

    def mark_built_in_allocator(self, node):
        """القيمة الحرفية وما فيها من حرفيّات تُبنى في مخصص قائمة_من أو نسخ مباشرة: تُقبل في وضع بلا_افتراضي."""
        if isinstance(node, (ListNode, DictNode)):
            node.sem_in_allocator = True
            for child in (node.elements if isinstance(node, ListNode) else list(node.keys) + list(node.values)):
                self.mark_built_in_allocator(child)

    def check_literal_allocation(self, node, literal_type):
        if (isinstance(literal_type, tuple) and literal_type[0] in ("list", "dict")
                and not getattr(node, "sem_in_allocator", False)):
            form = "list_of([...], a)" if literal_type[0] == "list" else "copy({...}, a)"
            self.no_default_error("a literal value that allocates from the default allocator", node,
                                  hint=f"write it as {form} with an explicit allocator, so it is built there directly.")
        return literal_type

    def type_has_managed(self, t, _seen=None):
        """هل في قيمة من هذا النوع نص أو قائمة أو قاموس (مباشرة أو في حقل هيكل أو عنصر مصفوفة)؟"""
        if t == "str" or (isinstance(t, tuple) and t and t[0] in ("list", "dict")):
            return True
        if isinstance(t, tuple) and t and t[0] == "array":
            return self.type_has_managed(t[1], _seen)
        if isinstance(t, tuple) and t and t[0] == "struct":
            _seen = set() if _seen is None else _seen
            if t[1] in _seen:
                return False
            _seen.add(t[1])
            try:
                fields = self.current_scope.get_struct(t[1])["fields"]
            except Exception:
                return False
            return any(self.type_has_managed(f["type"], _seen) for f in fields)
        return False

    def check_explicit_allocator(self, node, pointee, verb):
        """
        جديد(قيمة, م) و حرر(ص, م) بمخصص صريح: كانت الخانة لا تحمل قيمة مُدارة (العدّ لا يعرف المخصص). لا عدّ منذ
        الخطوة 4 من الترحيل: القيد ساقط (القرار المؤقت 15، معتمد).
        """
        if True or len(node.args) < 2 or is_default_allocator(node.args[1]):
            return
        if pointee != UNKNOWN and self.type_has_managed(pointee):
            self.raise_error(
                f"no {verb} with an explicit allocator for a slot of type '{type_to_arabic(pointee)}': it holds a managed value (a str, a list or a map)", node.args[1],
                hint="managed values allocate from the default allocator until their move to allocators is complete (0.7.0). Leave the allocator argument out.",
            )

    # ------------------------------------------------------------------ العمليات

    def numeric_peer(self, node, left_type, right_type, op):
        """
        نوع طرفي عملية عددية (design-numerics القسم 4.2): الحرفية تتكيف مع الطرف الآخر، ثم التوسيع الآمن بين النظيرين؛
        وما لا يسعه نوع واحد خطأ ترجمة (E0458). يرجع (اليسار، اليمين، المشترك).
        """
        if left_type != right_type:
            if self.literal_fits(node.right, left_type) and self.adapt_literal(node.right, left_type):
                right_type = left_type
            elif self.literal_fits(node.left, right_type) and self.adapt_literal(node.left, right_type):
                left_type = right_type
        common = peer_type(left_type, right_type)
        if common is None:
            hint = ("convert one of them explicitly: " + (f"{type_to_arabic(right_type)}(...) or {type_to_arabic(left_type)}(...)"))
            self.raise_error(f"'{op}' between '{type_to_arabic(left_type)}' and '{type_to_arabic(right_type)}': no type holds them both",
                             node, hint=hint, length=len(op))
        return left_type, right_type, common

    def visit_BinaryOpNode(self, node):
        op = node.op
        left_first = not (op in ("==", "!=") and self.generic_enum_ctor(node.left) is not None)     # Box.empty == b: نوعه من b
        left_type = self.analyze_value(node.left) if left_first else None
        if op in ("and", "or"):         # الأيمن لا يُحسب إلا بعد الأيسر: x != nil and len(x) > 1 (0.22.0)
            self.push_narrowing(self.narrowing_facts(node.left, op == "and"))
            try:
                right_type = self.analyze_value(node.right)
            finally:
                self.pop_narrowing()
        else:
            right_type = self.analyze_expected(node.right, left_type) if self.generic_enum_ctor(node.right) else self.analyze_value(node.right)
            if not left_first:
                left_type = self.analyze_expected(node.left, right_type)
        oplen = len(op)
        if op not in ("and", "or") and is_numeric(left_type) and is_numeric(right_type):
            left_type, right_type, common = self.numeric_peer(node, left_type, right_type, op)
            node.sem_numeric = common           # المولّد يحوّل الطرفين إليه

        if op in ("and", "or"):
            if UNKNOWN in (left_type, right_type):
                return "bool"
            if left_type != "bool" or right_type != "bool":
                bad = left_type if left_type != "bool" else right_type
                self.raise_error(
                    f"the logical operator '{op}' needs boolean values but the type '{type_to_arabic(bad)}' was found",
                    node,
                    hint="use a comparison that gives true/false, like:  x > 0   or   x != 0",
                    length=oplen,
                )
            return "bool"

        if op in ("&", "|", "^", "<<", ">>"):
            if UNKNOWN in (left_type, right_type):
                return "int"
            if not is_integer(left_type) or not is_integer(right_type):
                bad = left_type if not is_integer(left_type) else right_type
                logical = {"&": "and", "|": "or"}.get(op)
                self.raise_error(
                    f"the bitwise operation '{op}' is only for integers but the type '{type_to_arabic(bad)}' was found", node,
                    hint=(f"for the logical operation use '{logical}'." if logical and "bool" in (left_type, right_type)
                          else "the bitwise operations are on integers (in two's complement)."),
                    length=oplen,
                )
            if op in ("<<", ">>"):
                node.sem_numeric = left_type        # الإزاحة بعرض اليسار، ومقدارها أي صحيح
                return left_type
            return node.sem_numeric

        if op in (">", "<", ">=", "<=", "==", "!="):
            if UNKNOWN in (left_type, right_type):
                return "bool"
            if is_pointer(left_type) or is_pointer(right_type):
                if op not in ("==", "!="):
                    self.raise_error(
                        "pointers are only compared with '==' and '!='", node,
                        hint="to compare what they point at write deref(a) and deref(b).", length=oplen,
                    )
                if "none" not in (left_type, right_type) and left_type != right_type:
                    both = is_pointer(left_type) and is_pointer(right_type)
                    self.raise_error(
                        f"cannot compare '{type_to_arabic(left_type)}' with '{type_to_arabic(right_type)}'"
                        + (": two different kinds of pointer" if both else ""),
                        node, hint=None if both else "a pointer is compared with a pointer of its type, or with nil. "
                        "To compare what it points at write deref(pointer).", length=oplen,
                    )
                return "bool"           # مقارنة بالهوية: هل هما الخانة نفسها؟
            if op in ("==", "!="):
                if left_type == "none" or right_type == "none":
                    other, side = (right_type, node.right) if left_type == "none" else (left_type, node.left)
                    if getattr(side, "sem_unwrap", False):
                        # متغير مضيَّق يُقارن بلاشيء: المقارنة على قيمته الاختيارية نفسها
                        side.sem_unwrap = False
                        other = side.sem_declared if isinstance(side, GetFieldNode) else self.current_scope.lookup(side.name).type
                        side.sem_type = other           # المولّد يقرأ القيمة الاختيارية نفسها
                    if other not in ("none", "rawptr") and not is_optional(other) and not nullable_pointer(other) \
                            and not is_slice(other):        # شريحة بلا بيانات (حُرّرت) تساوي لاشيء، كالمؤشرات
                        self.raise_error(
                            f"'{self.describe_operand(side)}' of type '{type_to_arabic(other)}' is never nil", node,
                            hint="nil is only for an optional type (str?, i64?...) and for pointers. And a name freed with free is not used after it.",
                            length=oplen,
                        )
                    return "bool"
                # selected == h: مقبضان، وقد يكون أيهما nil (docs/design-name-in-place.md)
                if is_optional(left_type) or is_optional(right_type):
                    knows = [lang_types.handle_item(t[1] if is_optional(t) else t) for t in (left_type, right_type)]
                    if knows[0] is not None and knows[0] == knows[1]:
                        node.sem_handles = True
                        return "bool"
                # نوع المبرمج (0.20.0، البند 4): '==' دالته المكتوبة، وإلا مشتقة حقلاً حقلاً
                if self.compare_operator(node, op, left_type, right_type):
                    return "bool"
                if is_optional(left_type) and is_optional(right_type):
                    # لا يولّد المولّد مقارنة لاثنتين اختياريتين: كان E0289 يصل المستخدم من مرحلة التوليد
                    self.raise_error(
                        f"'{op}' between two optional values ('{type_to_arabic(left_type)}') is not supported", node,
                        hint="check for 'nil' first (if x != nil) so the type is narrowed inside the block.",
                        length=oplen,
                    )
                if is_aggregate_like(left_type) or is_aggregate_like(right_type):
                    self.raise_error(
                        "comparing lists, arrays, maps and structs directly is not supported",
                        node,
                        hint="compare the items one by one (like a[0] == b[0]). the comparison of a struct is derived, and of a list, an array or a map it is not.",
                        length=oplen,
                    )
                if is_numeric(left_type) and is_numeric(right_type):
                    return "bool"
                if left_type != right_type:
                    self.raise_error(
                        f"cannot compare the different types '{type_to_arabic(left_type)}' and '{type_to_arabic(right_type)}'",
                        node, length=oplen,
                        hint=self.optional_hint(left_type if is_optional(left_type) else right_type),
                    )
                return "bool"
            # مقارنات الترتيب
            if is_numeric(left_type) and is_numeric(right_type):
                return "bool"
            if left_type == "char" and right_type == "char":
                return "bool"
            if left_type == "str" and right_type == "str":
                return "bool"           # بترتيب نقاط الترميز (لا ترتيباً معجمياً عربياً)
            # نوع المبرمج (0.20.0، البند 4): '<' دالته أو مشتقة معجمياً، و'>' و'<=' و'>=' تُبنى منها
            if self.compare_operator(node, op, left_type, right_type):
                return "bool"
            if left_type != right_type:
                self.raise_error(
                    f"cannot compare the different types '{type_to_arabic(left_type)}' and '{type_to_arabic(right_type)}'",
                    node, length=oplen,
                )
            written = type_to_source(left_type)
            own_type = isinstance(left_type, tuple) and left_type and left_type[0] in ("struct", "enum")
            self.raise_error(
                f"the comparison '{op}' is not supported for the type '{type_to_arabic(left_type)}'",
                node, length=oplen,
                # 0.20.0 (البند 4): ترتيب الهيكل مشتق، وما سواه (قائمة ومصفوفة وقاموس واختياري ومؤشر دالة) لا يُرتَّب
                hint=(f"the order of a struct is derived field by field; for this type write  "
                      f"func <(a {written}, b {written}) bool" if own_type and written else
                      "a function has no order: compare what it returns when it is called."
                      if lang_types.is_function_type(left_type) else
                      "lists, arrays, maps and optional values have no order: compare their items one by one."),
            )

        # العمليات الحسابية
        if UNKNOWN in (left_type, right_type):
            return UNKNOWN
        if op == "+" and "str" in (left_type, right_type):
            # '+' على نصين يدمجهما في نص جديد. لا تحويل ضمنياً: نص مع أي نوع آخر خطأ، والتحويل صريح.
            if left_type == right_type:
                if not self.constant_text(node):
                    self.no_default_error("'+' on two non-constant strings allocates from the default allocator", node,
                                          hint="join them with an explicit allocator: concat(a, b, alloc); two constants are folded.",
                                          length=1)
                return "str"
            other = right_type if left_type == "str" else left_type
            if other in ("int", "float", "bool", "char"):
                hint = ("convert the value explicitly so both sides are strings: \"the number \" + str(5)   "
                        "or separate the values with a comma inside print: print(\"the number\", 5)")
            else:
                hint = ("'+' joins a str with a str only. Inside print separate the values with a comma: print(\"the value \", x)   "
                        "or join an item or a field of it after converting it: \"...\" + str(a[0])")
            self.raise_error(
                f"cannot add '{type_to_arabic(left_type)}' and '{type_to_arabic(right_type)}' with '+': the two types differ and there is no automatic conversion",
                node, hint=hint, length=oplen,
            )
        if not is_numeric(left_type) or not is_numeric(right_type):
            hint = None
            if is_pointer(left_type) or is_pointer(right_type):
                hint = "no arithmetic on pointers. Did you mean deref(pointer)?"
            elif "bool" in (left_type, right_type):
                hint = "boolean values do not take part in arithmetic."
            self.raise_error(
                f"the operation '{op}' is not supported for the types '{type_to_arabic(left_type)}' and '{type_to_arabic(right_type)}'",
                node, hint=hint, length=oplen,
            )

        if (op in ("/", "%") and is_integer(left_type) and is_integer(right_type)
                and isinstance(node.right, NumberNode) and node.right.value == 0):
            self.raise_error(
                "division by zero",
                node, hint="the divisor here is always zero.", length=oplen,
            )

        return node.sem_numeric

    def visit_UnaryOpNode(self, node):
        expr_type = self.analyze_value(node.expr)
        if expr_type == UNKNOWN:
            return {"-": UNKNOWN, "~": "int"}.get(node.op, "bool")
        if node.op == "~":
            if not is_integer(expr_type):
                self.raise_error(
                    f"the bitwise not '~' is only for integers but the type '{type_to_arabic(expr_type)}' was found", node,
                    hint="for a logical not write 'not'." if expr_type == "bool" else None,
                )
            return expr_type
        if node.op == "not":
            if expr_type != "bool":
                self.raise_error(
                    f"'not' needs a boolean value but the type '{type_to_arabic(expr_type)}' was found",
                    node, hint="for example: not (x > 5)",
                )
            return "bool"
        elif node.op == "-":
            if not is_numeric(expr_type):
                self.raise_error(
                    f"the minus operator '-' only applies to numbers but the type '{type_to_arabic(expr_type)}' was found",
                    node,
                )
            if lang_types.NUMERIC_INFO[expr_type][1] is False:
                self.raise_error(f"'-' on '{type_to_arabic(expr_type)}': an unsigned type has no negative", node,
                                 hint="convert it to a signed type first: i64(x)")
            return expr_type
        return expr_type

    # -------------------------------------------------------------- الحاويات

    def optional_elements(self, elem_types, elements, spec, kind_desc):
        """عناصر حرفية حيث يُنتظر ن؟: كل عنصر من ن أو لاشيء أو ن؟، والنوع هو المتوقع (القسم 14.1)."""
        for t, element in zip(elem_types, elements):
            self.check_assignable(spec, t, element,
                                  f"item {kind_desc} is of type '{type_to_arabic(t)}' and '{type_to_arabic(spec)}' was expected")
        return spec

    def _unify_element_types(self, elem_types, node, kind_desc, hint_mix=True):
        known = [t for t in elem_types if t != UNKNOWN]
        if not known:
            return UNKNOWN
        pointer = next((t for t in known if is_pointer(t)), None)
        if pointer is not None:
            known = [pointer if t == "none" else t for t in known]      # لاشيء بين مؤشرات: مؤشر فارغ
        first_t = known[0]
        for t in known[1:]:
            if t != first_t:
                hint = None
                if hint_mix and {first_t, t} == {"int", "float"}:
                    hint = "write the integers as fractions (like 1.0) so the types match."
                self.raise_error(
                    f"every item of {kind_desc} must be of the same type (expected '{type_to_arabic(first_t)}' and found '{type_to_arabic(t)}')",
                    node, hint=hint,
                )
        return first_t

    def visit_ArrayNode(self, node):
        if not node.elements:
            self.raise_error("an array needs at least one item", node)
        elem_types = [self.analyze_value(e) for e in node.elements]
        first_t = self._unify_element_types(elem_types, node, "the array")

        if node.capacity is not None:
            cap_type = self.analyze_value(node.capacity)
            if cap_type not in ("int", UNKNOWN):
                self.raise_error(
                    f"an array's size must be an integer but '{type_to_arabic(cap_type)}' was found",
                    node.capacity,
                )
            if isinstance(node.capacity, NumberNode) and node.capacity.value != len(node.elements):
                self.warn(
                    f"the declared size ({node.capacity.value}) differs from how many items there are ({len(node.elements)})",
                    node.capacity,
                    hint=f"the array's size will actually be {len(node.elements)}.",
                )

        arr_type = ("array", first_t, len(node.elements))
        return arr_type

    def visit_ListNode(self, node):
        return self.check_literal_allocation(node, self.list_literal(node))

    def visit_DictNode(self, node):
        return self.check_literal_allocation(node, self.dict_literal(node))

    # ----------------------------------------------------------- الإسناد

    def visit_ConstAssignNode(self, node):
        declared, type_error = None, None
        if node.expected_type:
            declared, type_error = self.try_resolve_declared(node.expected_type, node)
        if type_error and self.is_empty_literal(node.value_expr):
            raise type_error            # لا تحذير «بلا نوع عناصر» فوق خطأ في النوع المكتوب نفسه
        val_type = self.analyze_expected(node.value_expr, declared)

        if self.current_scope.contains_locally(node.var_name):
            self.raise_error(
                f"the variable or constant '{node.var_name}' is already defined in this scope", node,
                hint="pick another name for the constant.", length=len(node.var_name),
                column=node.column + len("const") + 1,
            )

        if type_error:
            raise type_error
        if node.expected_type:
            var_type = self.apply_declared(declared, val_type, node.value_expr, what="the assigned value")
        else:
            var_type = val_type
        from .ownership import holds_dynamic, layouts
        if holds_dynamic(layouts(self), var_type):
            self.raise_error(f"a constant never changes, so '{node.var_name}' is not dynamic", node.value_expr,
                             hint='write a list [1, 2] or a map {"a": 1}, with no dynlist or dynmap.')

        self.current_scope.define(node.var_name, Symbol(node.var_name, var_type, is_const=True))

    def visit_ZeroNode(self, node):
        return getattr(node, "sem_type", UNKNOWN)

    def no_zero(self, t):
        """None إن كان للنوع صفر (0.24.0)، وإلا (النوع الذي لا صفر له، أين هو): الأعداد وbyte وbool، ومصفوفة منها، وهيكل كل حقوله منها."""
        if t in lang_types.NUMERIC_INFO or t in ("bool", "byte"):
            return None
        if isinstance(t, tuple) and t[0] == "array":
            return self.no_zero(t[1])
        if isinstance(t, tuple) and t[0] == "struct":
            names, types = self.struct_table[t[1]][:2]
            info = self.current_scope.lookup_struct(t[1]) or {}
            defaults = {f["name"]: f.get("default") for f in info.get("fields", ())}
            for name, ft in zip(names, types):
                default = defaults.get(name)
                if default is not None and not (isinstance(default, (NumberNode, FloatNode, BoolNode)) and not default.value):
                    return t, f"the field '{name}' of '{lang_types.struct_display(t[1])}' starts at another value"
                found = self.no_zero(ft)
                if found is not None:
                    return found[0], f"the field '{name}' of '{lang_types.struct_display(t[1])}'"
            return None
        return t, None

    def starts_at_zero(self, t):
        """حقل يُترك عند البناء فيبدأ بأصفار (0.25.0): مصفوفة أعداد، كالمتغير. والعدد وحده يُعطى قيمته."""
        return isinstance(t, tuple) and t[0] == "array" and self.no_zero(t) is None

    def check_zero_start(self, node, declared):
        """«counts array[i64, 256]» بلا قيمة. وغير المصفوفة يحتاج قيمته: لا قيمة تُخترع له."""
        name, value = node.var_name, node.value_expr
        value.sem_type = declared
        if declared in (None, UNKNOWN):
            return
        shown = type_to_arabic(declared)
        if not (isinstance(declared, tuple) and declared[0] == "array"):
            kind = declared[0] if isinstance(declared, tuple) else declared
            example = ("0" if lang_types.is_integer(declared) else "0.0" if declared in lang_types.NUMERIC_INFO else {"str": '""', "bool": "false", "char": "'a'"}.get(declared)) \
                or {"list": f"{type_to_source(declared)}()" if lang_types.is_dynamic(declared) else "[]", "opt": "nil",
                    "dict": f"{type_to_source(declared)}()" if lang_types.is_dynamic(declared) else "{}"}.get(kind, "value")
            self.raise_error(f"'{name}' has no value", value, length=len(name),
                             hint=f"write:  {name} {type_to_source(declared)} = {example}  . only an array of numbers starts at zero with no value.")
        found = self.no_zero(declared)
        if found is not None:
            what = type_to_arabic(found[0])
            hint = f"write the {declared[2]} items:  {name} {type_to_source(declared)} = [...]  . or use a list:  dynlist[{type_to_source(declared[1])}]()  and append to it."
            if not found[1]:
                self.raise_error(f"'{name}' has no value, and '{what}' has no zero to start at", value, length=len(name), hint=hint)
            where = found[1] if "starts at" in found[1] else f"{found[1]} is of that type"
            self.raise_error(f"'{name}' has no value, and '{what}' has no zero to start at: {where}", value, length=len(name), hint=hint)

    def warn_deferred(self, node):
        known = self.current_scope.lookup(node.var_name)
        if self.deferred_mention(node.var_name) and (known is None or known.place is None or isinstance(node, BindNode)):
            self.warn(
                f"a new assignment to '{node.var_name}' after it was named in 'closure': the closure will work on the new value, not the old one",
                node, hint="a closure is evaluated when the block is left, with the variables' values at that moment. Put the new value in another variable.",
                length=len(node.var_name),
            )

    def visit_AssignNode(self, node):
        self.warn_deferred(node)
        declared, type_error = None, None
        if node.expected_type:
            declared, type_error = self.try_resolve_declared(node.expected_type, node)
        # النوع المتوقع للقيمة: المصرّح به، أو نوع المتغير إن كان معرّفاً (دون رفع خطأ هنا)
        try:
            existing = self.assignment_symbol(node.var_name, node)
        except CompilerError:
            existing = None
        expected = declared if declared is not None else (existing.type if existing else None)
        if type_error and (self.is_empty_literal(node.value_expr) or isinstance(node.value_expr, ZeroNode)):
            raise type_error            # لا تحذير «بلا نوع عناصر» فوق خطأ في النوع المكتوب نفسه
        if isinstance(node.value_expr, ZeroNode):
            self.check_zero_start(node, declared)
        if isinstance(node.value_expr, (FuncCallNode, CallExprNode)):       # err = f(): تُسمّى الصيغة القديمة وبديلها
            probe = self.analyze_expected(node.value_expr, expected, allow=True)
            if is_fallible(probe):
                self.fallible_misuse(node.value_expr, probe, "" if probe[1] == "void" else f"{node.var_name} = ")
            val_type = probe
            if probe == "void":
                val_type = self.analyze_value(node.value_expr)
        else:
            val_type = self.analyze_expected(node.value_expr, expected)
        symbol = self.assignment_symbol(node.var_name, node)
        name_len = len(node.var_name)
        if type_error:
            raise type_error

        if symbol:
            if symbol.is_const:
                self.raise_error(
                    f"the value of the constant '{node.var_name}' cannot be changed", node,
                    hint="constants do not change after they are defined; use an ordinary variable if you want to change the value.",
                    length=name_len,
                )
            # 0.20.0 (البند 5): المعامل للقراءة، ولا يُسنَد إليه
            self.check_place_writable(node.var_name, node, "cannot be assigned to", length=name_len)
            if node.expected_type:
                same = (declared == symbol.type if is_optional(declared) or is_optional(symbol.type)
                        else self.matches_kind(declared, symbol.type) if isinstance(declared, tuple)
                        else declared == symbol.type or symbol.type == UNKNOWN)
                if not same:
                    self.raise_error(
                        f"the variable '{node.var_name}' was defined earlier with the type '{type_to_arabic(symbol.type)}' and cannot be defined again with the type '{node.expected_type}'",
                        node, length=name_len,
                    )
            if symbol.type == UNKNOWN:
                symbol.type = val_type
                return None
            if val_type == UNKNOWN:
                return None
            self.check_assignable(
                symbol.type, val_type, node,
                f"cannot assign a value of type '{type_to_arabic(val_type)}' to the variable '{node.var_name}' of type '{type_to_arabic(symbol.type)}'",
            )
            self.after_assignment(node.var_name, symbol.type, val_type)
            self.place_written(VarNode(node.var_name))
            if symbol.place is not None:
                self.mark_read(node.var_name)           # الكتابة بالاسم تغيّر أصله، فليست قيمة لا يقرؤها أحد
        else:
            if node.expected_type:
                var_type = self.apply_declared(declared, val_type, node.value_expr)
            else:
                var_type = val_type
                if val_type == "none":
                    self.raise_error(
                        f"'{node.var_name}' starts with the value nil and no type", node,
                        hint=f"write its optional type: {node.var_name} str? = nil (or i64?, list[str]?...)",
                        length=len(node.var_name),
                    )
            self.warn_type_name(node.var_name, node, "the variable")
            symbol = Symbol(node.var_name, var_type)
            symbol.def_line = node.line
            symbol.def_node = node
            self.current_scope.define(node.var_name, symbol)
            self.declare_read_check(node.var_name, node)        # 0.20.0 (البند 3): يُفحص أنه يُقرأ
        return None

    # ------------------------------------------------------------- الفهرسة

    def container_type_of(self, var_name, node):
        if isinstance(var_name, str):
            col = max(1, getattr(node, "column", 1) - len(var_name))
            symbol = self.lookup_variable(var_name, node, column=col)
            if is_optional(symbol.type) and self.narrowed_type(var_name) is not None and hasattr(node, "var_name"):
                node.var_name = VarNode(var_name, line=node.line, column=col)       # f[0] بعد f != nil (0.22.1): كقراءة الاسم
                return self.analyze_value(node.var_name)
            return symbol.type
        return self.analyze_value(var_name)

    @staticmethod
    def _const_int_value(expr):
        if isinstance(expr, NumberNode):
            return expr.value
        if isinstance(expr, UnaryOpNode) and expr.op == "-" and isinstance(expr.expr, NumberNode):
            return -expr.expr.value
        return None

    def _check_array_bounds(self, container_type, index_expr):
        if isinstance(container_type, tuple) and container_type[0] == "array":
            v = self._const_int_value(index_expr)
            if v is not None and not (0 <= v < container_type[2]):
                self.raise_error(
                    f"the index {v} is outside the array's bounds (the size is {container_type[2]})",
                    index_expr,
                    hint=f"the valid indexes are 0 to {container_type[2] - 1}.",
                )

    def _index_container_error(self, container_type, node):
        hint = None
        if container_type == "str":
            hint = "strings are not changed in place; build a new one with replace() or with cut() and '+'."
        elif is_optional(container_type):
            hint = "it may be nil. check it first:  if x != nil:  and then x[0] works inside."
        elif is_pointer(container_type):
            self.raise_error(
                "a pointer cannot be indexed", node, hint="indexing does not dereference a pointer on its own; write deref(pointer)[index].",
            )
        self.raise_error(
            f"the type '{type_to_arabic(container_type)}' does not support indexing", node,
            hint=hint or "indexing is available for arrays, lists and maps only.",
        )

    # ---------------------------------------------------------------- q[a:b] (0.24.0)

    @staticmethod
    def takes_part(spec):
        """هل المعامل list[T] (لا dynlist، فهو يأخذ القائمة كلها)؟"""
        return isinstance(spec, tuple) and bool(spec) and spec[0] == "list" and not lang_types.is_dynamic(spec)

    def allow_part(self, arg):
        if isinstance(arg, ListPartNode):
            arg.sem_part_ok = True

    def visit_ListPartNode(self, node):
        shown = part_text(node)
        base = node.base
        if isinstance(base, ListPartNode):
            self.allow_part(base)
            self.analyze_value(base)
            self.raise_error("a part of a part: write one part with the two ends you want", node, length=1, hint=f"{place_text(base.base) or 'q'}[a:b] counts from the start of the list.")
        t = self.analyze_value(base)
        for end in (node.start, node.stop):
            if end is None:
                continue
            et = self.analyze_value(end)
            if et != UNKNOWN and not is_integer(et):
                self.raise_error(f"the ends of a part are integers but '{type_to_arabic(et)}' was found", end)
            value = self.literal_value(end)
            if isinstance(value, int) and value < 0:
                self.raise_error("the ends of a part count from the start of the list, so none is negative", end,
                                 hint=f"to leave out the last items:  {place_text(base) or 'q'}[:len({place_text(base) or 'q'}) - {-value}]")
        if t == UNKNOWN:
            return UNKNOWN
        kind = t[0] if isinstance(t, tuple) else t
        if kind == "str":
            self.raise_error("a part of a text is taken with sub or byte_slice, not with [a:b]", node, length=1, hint="sub(text, start, end) counts characters, and byte_slice counts bytes.")
        if kind not in ("list", "array"):
            self.raise_error(f"[a:b] takes a part of a list or an array, not of '{type_to_arabic(t)}'", node, length=1,
                             hint="chunk(slice, start, end) takes a part of a slice." if kind == "slice" else self.optional_hint(t))
        if place_base_name(base) is None:
            self.raise_error("a part is taken from a list that has a name", node, length=1, hint=f"put the list in a name on the line before:  q = ...  and then  q[a:b]")
        first, last = self.literal_value(node.start) if node.start is not None else 0, self.literal_value(node.stop) if node.stop is not None else None
        if isinstance(first, int) and isinstance(last, int) and first > last or kind == "array" and any(isinstance(x, int) and x > t[2] for x in (first, last)):
            self.raise_error(f"the part {shown} is outside the {'array of ' + str(t[2]) + ' items' if kind == 'array' else 'list'}", node, length=1,
                             hint="the first end is not after the second, and neither is after the length.")
        if not getattr(node, "sem_part_ok", False):
            self.raise_error(f"{shown} is read in its place, and is not kept: it is an argument for a list[T], what a 'loop' goes over, or inside copy(...)", node, length=1,
                             hint=f"to keep it take a copy:  copy({shown})")
        return ("list", t[1])

    def visit_IndexNode(self, node):
        container_type = self.container_type_of(node.var_name, node)
        node.sem_held = container_type
        if lang_types.is_tuple(container_type):
            return self.tuple_item(node, container_type)
        idx_type = self.analyze_value(node.index_expr)

        if container_type == UNKNOWN or idx_type == UNKNOWN:
            return UNKNOWN
        if lang_types.is_slots(container_type):
            item = lang_types.slots_item(container_type)
            self.check_handle(idx_type, item, node.index_expr, place_text(node.var_name if not isinstance(node.var_name, str) else VarNode(node.var_name)) or "units",
                              getattr(self, "asked_place", None) is node)
            return item
        if (isinstance(container_type, tuple) and container_type[0] == "dict" and container_type[1] != idx_type
                and self.adapt_literal(node.index_expr, container_type[1])):
            idx_type = container_type[1]            # الحرفية تأخذ نوع المفتاح

        low = self.index_low_level(container_type, idx_type, node)
        if low is not None:
            return low
        if isinstance(container_type, tuple):
            kind = container_type[0]
            if kind in ("array", "list"):
                if not is_integer(idx_type):
                    self.raise_error(
                        f"a list's or an array's index must be an integer but '{type_to_arabic(idx_type)}' was found",
                        node.index_expr,
                    )
                self._check_array_bounds(container_type, node.index_expr)
                return value_type(container_type[1])
            elif kind == "dict":
                key_type, val_type = container_type[1], container_type[2]
                if idx_type != key_type and not widens(idx_type, key_type):
                    self.raise_error(
                        f"the map's key should be of type '{type_to_arabic(key_type)}', not '{type_to_arabic(idx_type)}'",
                        node.index_expr,
                    )
                return val_type

        if container_type == "str":
            if not is_integer(idx_type):
                self.raise_error(
                    f"a string's index must be an integer but '{type_to_arabic(idx_type)}' was found",
                    node.index_expr,
                )
            return "char"

        self._index_container_error(container_type, node)

    def visit_IndexAssignNode(self, node):
        # 0.20.0 (البند 5): الكتابة في عنصر معامل للقراءة خطأ
        self.check_place_writable(node.var_name, node, "writing into an item of it changes it", through=True)
        # اسم[حجم] = [عناصر]: إسناد إلى عنصر حاوية معرّفة، أو الصيغة القديمة لتعريف مصفوفة
        array_form = getattr(node, "array_form", None)
        if array_form is not None:
            existing = self.current_scope.lookup(node.var_name)
            # الشجرة المنوَّعة: قرار الصيغة (تعريف مصفوفة أم إسناد إلى عنصر) يُعلَّق للمولّد
            node.sem_array_form = index_assign_is_array_form(existing.type if existing else None)
            if node.sem_array_form:
                count = len(array_form.value_expr.elements)
                name_at = VarNode(node.var_name, line=node.line,
                                  column=max(1, node.column - len(node.var_name)))
                self.removed_form(
                    "the old form for defining an array was removed", name_at,
                    hint=(f"to assign the whole array again write: {node.var_name} = [...]" if existing else
                          f"write: {node.var_name} array[item_type, {count}] = [...]"),
                    length=len(node.var_name),
                )
                result = self.analyze(array_form)
                self.assigned.add(node.var_name)
                self.annotate_variable(array_form)
                defined = self.current_scope.lookup(node.var_name)
                self.fixes.append({"module": self.module.key if self.module is not None else None, 
                    "line": node.line, "name": node.var_name,
                    "kind": "array_reassign" if existing else "array_decl",
                    "type": type_to_source(defined.type) if defined else None,
                })
                return result

        container_type = self.container_type_of(node.var_name, node)
        node.sem_held = container_type
        idx_type = self.analyze_value(node.index_expr)
        slot_type = None
        if isinstance(container_type, tuple) and container_type:
            if container_type[0] in ("list", "array", "ptr", "slice"):
                slot_type = value_type(container_type[1])       # الحرفية تتكيف مع نوع العنصر
            elif container_type[0] == "dict":
                slot_type = container_type[2]
            elif lang_types.is_slots(container_type):
                slot_type = lang_types.slots_item(container_type)
        self.check_not_fixed(IndexNode(node.var_name, node.index_expr), node, "its items are not replaced")
        self.place_written(IndexNode(node.var_name, node.index_expr))
        val_type = self.analyze_expected(node.value_expr, slot_type)

        if UNKNOWN in (container_type, idx_type, val_type):
            return None
        if lang_types.is_slots(container_type):
            item = lang_types.slots_item(container_type)
            self.check_handle(idx_type, item, node.index_expr, place_text(node.var_name if not isinstance(node.var_name, str) else VarNode(node.var_name)) or "units")
            self.check_assignable(item, val_type, node.value_expr, f"the value's type '{type_to_arabic(val_type)}' does not match the item type '{type_to_arabic(item)}'")
            return None

        low = self.index_low_level(container_type, idx_type, node, writing=True)
        if low is not None:
            self.check_assignable(
                low, val_type, node.value_expr,
                f"the value's type '{type_to_arabic(val_type)}' does not match the item type '{type_to_arabic(container_type[1])}'",
            )
            return None
        if isinstance(container_type, tuple):
            kind = container_type[0]
            if kind in ("array", "list"):
                if not is_integer(idx_type):
                    self.raise_error(
                        f"a list's or an array's index must be an integer but '{type_to_arabic(idx_type)}' was found",
                        node.index_expr,
                    )
                self._check_array_bounds(container_type, node.index_expr)
                self.check_assignable(
                    value_type(container_type[1]), val_type, node.value_expr,
                    f"the value's type '{type_to_arabic(val_type)}' does not match the list's item type '{type_to_arabic(container_type[1])}'",
                    holder=("list",),
                )
                return None
            elif kind == "dict":
                key_type, expected_val_type = container_type[1], container_type[2]
                if idx_type != key_type:
                    self.raise_error(
                        f"the map's key type '{type_to_arabic(idx_type)}' does not match the expected '{type_to_arabic(key_type)}'",
                        node.index_expr,
                    )
                self.check_assignable(
                    expected_val_type, val_type, node.value_expr,
                    f"the value's type '{type_to_arabic(val_type)}' does not match the map's value type '{type_to_arabic(expected_val_type)}'",
                    holder=("dict", container_type[1]),
                )
                return None

        self._index_container_error(container_type, node)

    def is_deref_call(self, node):
        """هل العقدة استدعاء محتوى(...) المدمجة (لا دالة للمستخدم بالاسم نفسه)؟"""
        if not isinstance(node, FuncCallNode):
            return False
        builtin = resolve_builtin(node.name, self.current_scope)
        return builtin is not None and builtin.special == "deref"

    def require_deref_target(self, call, op_text):
        if not self.is_deref_call(call):
            for a in call.args:
                self.analyze_value(a)
            self.raise_error(
                f"the left side of '{op_text}' cannot be assigned to: the result of calling '{call.name}' is not a place", call,
                hint="you can assign to a variable, to an item by index a[i], to a struct's field value.field, or to deref(pointer).",
                length=len(call.name),
            )

    def visit_DerefAssignNode(self, node):
        self.require_deref_target(node.target, "=")
        target_type = self.analyze_value(node.target)
        val_type = self.analyze_expected(node.value_expr, target_type if target_type != UNKNOWN else None)
        if UNKNOWN in (target_type, val_type):
            return None
        self.check_assignable(
            target_type, val_type, node.value_expr,
            f"the value's type '{type_to_arabic(val_type)}' does not match the pointee's type '{type_to_arabic(target_type)}'",
        )
        return None

    def pointer_mismatch_hint(self, target, value):
        if is_pointer(target) and is_pointer(value) and target != value:
            return "no conversion between pointer types: every pointer[T] points at a slot of that very type T."
        if is_pointer(target) and not is_pointer(value) and value not in ("none", UNKNOWN) \
                and is_assignable(target[1], value):
            return "a pointer is made with new(value); and writing into its slot is deref(pointer) = value."
        if is_pointer(value) and not is_pointer(target) and is_assignable(target, value[1]):
            return "this value is a pointer; what it points at is read with deref(pointer)."
        return None

    def analyze_new(self, node, expected_pointee=None):
        """جديد(قيمة): نوعها مؤشر[نوع القيمة]، والسياق يكمّله (عدد حيث يُنتظر كسر، [] و لاشيء بنوعها)."""
        if len(node.args) == 1:
            self.no_default_error("'new' with no allocator allocates from the default one", node, hint="new(value, a).",
                                  length=len(node.name))
        val_type = self.analyze_expected(node.args[0], expected_pointee)
        if len(node.args) == 2:
            require_allocator(self, self.analyze_value(node.args[1]), node.args[1], "the second argument to 'new'")
        if val_type == UNKNOWN:
            return UNKNOWN
        if val_type == "void":
            self.raise_error("cannot make a pointer: there is no value to point to", node.args[0],
                             hint="the function called returns no value.")
        pointee = val_type
        if expected_pointee is not None and expected_pointee != UNKNOWN and is_assignable(expected_pointee, val_type):
            pointee = expected_pointee
        if pointee == "none":
            self.raise_error(
                "cannot make a pointer to 'nil' without a type", node.args[0],
                hint="declare the pointer's type so the slot's type is known, like:  p pointer[pointer[i64]] = new(nil)   or   p pointer[str] = new(nil)",
            )
        self.check_explicit_allocator(node, pointee, "an allocation")
        return ("ptr", pointee)

    def is_new_call(self, node):
        if not (isinstance(node, FuncCallNode) and len(node.args) in (1, 2)
                and all(name is None for name in node.arg_names)):
            return False
        builtin = resolve_builtin(node.name, self.current_scope)
        return builtin is not None and builtin.special == "new"

    def visit_AugAssignNode(self, node):
        target = node.target
        # 0.20.0 (البند 5): س += .. كتابةٌ في المكان كالإسناد
        self.check_place_writable(target, target, f"'{node.op}=' changes it",
                                  through=not isinstance(target, VarNode))
        op_text = node.op + "="
        if isinstance(target, VarNode):
            self.no_read_mark += 1          # 0.20.0 (البند 3): الهدف كتابة لا قراءة
            try:
                symbol = self.lookup_variable(target.name, target)
            finally:
                self.no_read_mark -= 1
            if symbol.place is not None:
                self.mark_read(target.name)         # تغيّر الأصل، لا قيمة لا يقرؤها أحد
            if symbol.is_const:
                self.raise_error(
                    f"the value of the constant '{target.name}' cannot be changed", target,
                    hint="constants do not change after they are defined; use an ordinary variable if you want to change the value.",
                    length=len(target.name),
                )
            target_type = symbol.type
        else:
            if isinstance(target, FuncCallNode):
                self.require_deref_target(target, op_text)
            target_type = self.analyze_value(target)
        val_type = self.analyze_value(node.value_expr)
        if not isinstance(target, VarNode):
            self.check_not_fixed(target, target, f"'{node.op}=' changes what is in it")

        if UNKNOWN in (target_type, val_type):
            return None
        if node.op == "+" and "str" in (target_type, val_type):
            # نص += نص: اختصار لـ س = س + ذيل. نص مع نوع آخر خطأ كما في '+'، بلا تحويل ضمني.
            if target_type == val_type:
                self.no_default_error("'+=' on a str allocates from the default allocator", node,
                                      hint="build the string with an explicit allocator: x = concat(x, tail, a).", length=2)
                return None
            if target_type == "str" and val_type in ("int", "float", "bool", "char"):
                hint = "convert the value explicitly so both sides are strings: x += str(5)"
            elif target_type == "str":
                hint = "'+=' appends a str to a str only; append an item or a field of it after converting it: x += str(a[0])"
            else:
                hint = "the place is not a str, so a str is not appended to it. To join them into a new str: s = str(x) + \"...\""
            self.raise_error(
                f"cannot add '{type_to_arabic(target_type)}' and '{type_to_arabic(val_type)}' with '+=': the two types differ and there is no automatic conversion",
                node, hint=hint, length=len(op_text),
            )
        if not is_numeric(target_type) or not is_numeric(val_type):
            hint = None
            if is_pointer(target_type) or is_pointer(val_type):
                hint = "no arithmetic on pointers. Did you mean deref(pointer)?"
            elif "bool" in (target_type, val_type):
                hint = "boolean values do not take part in arithmetic."
            elif node.op != "+" and target_type == "str":
                hint = "this operation is for numbers only."
            self.raise_error(
                f"the operation '{op_text}' is not supported for the types '{type_to_arabic(target_type)}' and '{type_to_arabic(val_type)}'",
                node, hint=hint, length=len(op_text),
            )
        if target_type == "int" and val_type == "float":
            self.raise_error(
                f"the result of '{op_text}' here is of type '{type_to_arabic(val_type)}' and cannot be stored in a place of type '{type_to_arabic(target_type)}'",
                node, hint="no automatic conversion from a fraction to an integer: round with math.trunc, floor, ceil or round.",
                length=len(op_text),
            )
        if (node.op in ("/", "%") and target_type == "int" and val_type == "int"
                and self._const_int_value(node.value_expr) == 0):
            self.raise_error(
                "division by zero", node,
                hint="the divisor here is always zero.", length=len(op_text),
            )
        return None

    # ------------------------------------------------------------ التحكم

    def check_condition(self, expr, what):
        """يفحص شرطاً (يجب أن يكون منطقياً) ويسجل الخطأ دون إيقاف فحص الجسم."""
        try:
            t = self.analyze_value(expr)
            if t not in ("bool", UNKNOWN):
                self.raise_error(
                    f"{what} must be a boolean value (true/false) but it is of type '{type_to_arabic(t)}'",
                    expr,
                    hint="use a comparison like:  x != 0   or   x > 5",
                )
        except CompilerError as e:
            self.errors.append(e)

    def visit_IfNode(self, node):
        self.check_condition(node.condition, "the condition of 'if'")
        branches = [node.body] + ([node.else_body] if node.else_body else [])
        narrowings = [self.narrowing_facts(node.condition, True), self.narrowing_facts(node.condition, False)]
        self.analyze_branches(branches, may_skip=not node.else_body, narrowings=narrowings)
        return None

    # ------------------------------------------------------ الطبقة المنخفضة: المنطقة الخطرة

    def in_slots_module(self):
        """ملف المكتبة الذي فيه Slots: وحده يرى ما فيها."""
        return self.in_std_module() and self.module.name == "collections"

    def in_std_module(self):
        return self.module is not None and self.module.is_std

    def unsafe_error(self, message, node, code, hint=None, length=None):
        """خطأ من أخطاء المنطقة الخطرة: يحمل معرّفاً ثابتاً (الحقل unsafe في --check --json)."""
        error = self.make_error(message, node, hint, length)
        error.unsafe = code
        return error

    def require_unsafe(self, what, node, length=None):
        if self.unsafe_depth == 0:
            raise self.unsafe_error(
                f"{what} is only written inside a 'danger' region", node, "unsafe-required",
                hint="put it in a  danger:  block, or in a function defined with  danger func ...", length=length,
            )

    def forbid_when_no_unsafe(self, what, node, length=None):
        if not self.allow_unsafe and not self.in_std_module():
            raise self.unsafe_error(
                f"{what} is refused by the --no-unsafe option", node, "unsafe-disabled",
                hint="this run does not allow manual memory; use lists, maps and the standard modules.", length=length,
            )

    def note_unsafe_site(self, kind, node):
        if not self.in_std_module():
            self.unsafe_sites[kind].add((self.file_label(), getattr(node, "line", 0), getattr(node, "column", 0)))

    def require_raw_element(self, t, node, what, column=None):
        """
        كانت القيم المُدارة ممنوعة في الذاكرة الخام ما دام العدّ قائماً (docs/low-level.md، القسم 4). منذ الخطوة 4
        من ترحيل 0.7.0 لا عدّ: النص والقائمة والقاموس مقابض تُخزَّن في الكتلة كأي بيانات، والملكية على كاتبها
        (القرار المؤقت 15 في docs/manual-memory.md، معتمد). الفحص يبقى نقطة واحدة إن عاد قيد، وهو معطَّل (لا يظهر تلميحه).
        """
        if False and t != UNKNOWN and self.type_has_managed(t):
            error = self.make_error(
                f"{what} cannot be of type '{type_to_arabic(t)}': it holds a managed value (a str, a list or a map)", node,
                hint="raw memory does not know what is in it: a str, a list or a map inside it is not freed with it and --debug-mem does not see it. Store integers, fractions and structs of those in it; and for strings and containers use a list, or a new(...) slot for every value.", column=column,
            )
            error.unsafe = "unsafe-managed"
            raise error

    def type_argument(self, arg, call):
        """وسيط هو نوع مكتوب (احجز(عدد, 10)، حوّل(م, مؤشر[بايت])): يُحل نوعاً، ولا يُحلَّل تعبيراً."""
        def written(node):
            if isinstance(node, TypeArgNode):
                return node.texpr
            if isinstance(node, VarNode):
                return TypeExpr(node.name, (), line=node.line, column=node.column)
            if isinstance(node, IndexNode) and isinstance(node.var_name, str):
                return TypeExpr(node.var_name, (written(node.index_expr),), line=node.line,
                                column=max(1, node.column - len(node.var_name)))
            self.raise_error(
                "the argument here is a written type (i64, byte, a struct's name, pointer[...], slice[...]), not a value", node,
                hint=f"the form is: {BUILTINS[call.name].usage}",
            )
        texpr = written(arg)
        self.element_context += 1
        try:
            resolved = self.resolve_declared(texpr, arg, column=texpr.column)
        finally:
            self.element_context -= 1
        if not is_concrete(resolved) or resolved in ("void", "none"):
            self.raise_error(f"the type '{texpr}' is not fully specified or does not fit here", arg, length=len(texpr))
        arg.sem_type_arg = resolved
        return resolved

    def visit_UnsafeBlockNode(self, node):
        self.forbid_when_no_unsafe("a 'danger' region", node, length=3)
        self.note_unsafe_site("block", node)
        self.unsafe_depth += 1
        try:
            return self.analyze_block(node.body)
        finally:
            self.unsafe_depth -= 1

    def visit_UncheckedNode(self, node):
        self.require_unsafe("'unchecked'", node, length=len("unchecked"))
        conversion = (isinstance(node.expr, FuncCallNode) and node.expr.name in SIZED_CONVERSIONS
                      and resolve_builtin(node.expr.name, self.current_scope) is not None)
        if not (isinstance(node.expr, IndexNode) or conversion):
            self.raise_error("'unchecked' comes before an indexing or a conversion to a fixed-size type: unchecked container[index], unchecked i8(x)", node, length=len("unchecked"))
        return self.analyze_value(node.expr)

    def index_low_level(self, container_type, idx_type, node, writing=False):
        """نوع قيمة حاوية[فهرس] لمؤشر (كتلة احجز) أو شريحة؛ None لغيرهما."""
        if not (is_pointer(container_type) or is_slice(container_type)):
            return None
        if is_pointer(container_type):
            self.require_unsafe("indexing a pointer p[i]", node)
            if isinstance(container_type[1], tuple) and container_type[1][0] == "struct" \
                    and container_type[1][1] in self.opaque_structs:
                self.opaque_by_value(container_type[1][1], node)
        if not is_integer(idx_type):
            self.raise_error(
                f"the index must be an integer but '{type_to_arabic(idx_type)}' was found", node.index_expr)
        return value_type(container_type[1])

    def visit_WhileNode(self, node):
        self.forget_assigned_in(node.body)
        self.check_condition(node.condition, "the condition of 'loop'")
        old_in_loop = self.in_loop
        self.in_loop = True
        self.loop_depth += 1
        before = set(self.assigned)
        self.push_narrowing(self.narrowing_facts(node.condition, True))
        try:
            self.analyze_block(node.body)
        finally:
            self.pop_narrowing()
            self.loop_depth -= 1
            self.in_loop = old_in_loop
        # الجسم قد لا يُنفَّذ ولا مرة، إلا في «طالما صواب» التي لا يُخرَج منها إلا من داخل الجسم
        always_enters = isinstance(node.condition, BoolNode) and node.condition.value is True
        if not always_enters:
            self.assigned = before
        return None

    def visit_ForInNode(self, node):
        self.forget_assigned_in(node.body)          # كما في loop بشرط: الدورة التالية ترى ما أُسنِد
        is_range = is_range_call(node.iterable_expr, self.current_scope)
        enum = self.enum_type_name(node.iterable_expr)
        node.sem_enum_iter = enum               # لكل ل في لون: أعضاء التعداد بترتيبها
        try:
            if enum is not None:
                iter_type = UNKNOWN
            elif is_range:
                self.analyze_builtin(node.iterable_expr, in_loop_header=True)
                iter_type = UNKNOWN
            else:
                self.allow_part(node.iterable_expr)
                iter_type = self.analyze_value(node.iterable_expr)
        except CompilerError as e:
            self.errors.append(e)
            iter_type = UNKNOWN

        elem_type = ("enum", enum) if enum is not None else "int" if is_range else UNKNOWN
        if iter_type != UNKNOWN:
            if isinstance(iter_type, tuple) and iter_type[0] in ("array", "list"):
                elem_type = value_type(iter_type[1])        # مصفوفة[طبيعي8, ن]: العنصر يُقرأ عدداً
            elif is_slice(iter_type):
                elem_type = value_type(iter_type[1])
            elif isinstance(iter_type, tuple) and iter_type[0] == "dict":
                elem_type = iter_type[1]
            elif lang_types.is_slots(iter_type):
                elem_type = lang_types.slots_item(iter_type)
            elif iter_type == "str":
                elem_type = "char"      # حروف النص بالترتيب (نقاط ترميز)
            else:
                hint = ("iteration is available for arrays and lists (their items), maps (their keys), strings (their characters) "
                        "and an enum (its members), and over range(start, end).")
                self.report(
                    f"cannot iterate over the type '{type_to_arabic(iter_type)}'",
                    node.iterable_expr, hint=hint,
                )

        # loop i, x in q: موضع العنصر ثم العنصر (0.25.0)، كما في القاموس: ما يُكتب بين [ ] ليصل إليه، ثم هو
        node.sem_counted = node.value_name is not None and isinstance(iter_type, tuple) and (iter_type[0] in ("list", "array") or lang_types.is_slots(iter_type))
        counted_type = elem_type
        if node.sem_counted:
            elem_type = "int" if not lang_types.is_slots(iter_type) else self.instantiate_generic_struct(lang_types.HANDLE, [counted_type], node)
        self.check_loop_variable(node, elem_type)
        map_value = UNKNOWN
        if node.value_name is not None:             # loop k, v in m: (0.24.0)
            at = VarNode(node.value_name, line=node.value_site[0], column=node.value_site[1])
            if isinstance(iter_type, tuple) and iter_type[0] == "dict":
                map_value = iter_type[2]
            elif node.sem_counted:
                map_value = counted_type
            elif iter_type != UNKNOWN or is_range or enum is not None:
                self.report("two names after 'loop' are for a map (its key and its value), and for a list or an array (the place of an item and the item)", at, length=len(node.value_name),
                            hint="to count the turns of another loop:  i = 0  before it and  i += 1  in it.")
            if node.value_name == node.item_name:
                self.report(f"the name '{node.value_name}' is written twice in the 'loop'", at, length=len(node.value_name))
            self.check_loop_variable(node, map_value, node.value_name, node.value_site[1])

        old_in_loop = self.in_loop
        self.in_loop = True
        self.loop_depth += 1
        self.warn_type_name(node.item_name, node, "the loop variable")
        self.current_scope.define(node.item_name, Symbol(node.item_name, elem_type))
        self.current_scope.lookup(node.item_name).of_loop = True        # unit = &... بالاسم نفسه: ownership.py يقول إنه اسم الحلقة
        node.sem_item_type = elem_type          # الشجرة المنوَّعة: نوع متغير الحلقة
        if node.value_name is not None:
            self.warn_type_name(node.value_name, VarNode(node.value_name, line=node.value_site[0], column=node.value_site[1]), "the loop variable")
            symbol = Symbol(node.value_name, map_value, read_only=not node.sem_counted)
            if not node.sem_counted:
                symbol.of_map = place_text(node.iterable_expr) or "the map"
            symbol.of_loop = True
            self.current_scope.define(node.value_name, symbol)
            node.sem_value_type = map_value
        before = set(self.assigned)
        self.assigned.update(node.names())
        try:
            self.analyze_block(node.body)
        finally:
            self.loop_depth -= 1
            self.in_loop = old_in_loop
            if node.value_name is not None:         # للقراءة في حلقته وحدها
                symbol.read_only = False
        # الحلقة قد لا تدور ولا مرة: ما أُسند داخلها (ومتغيرها نفسه) غير مضمون بعدها
        self.assigned = before
        return None

    def check_loop_variable(self, node, elem_type, name=None, column=None):
        """متغير الحلقة لا يتجاوز ثابتاً ولا يغيّر نوع متغير موجود في النطاق نفسه."""
        name = name or node.item_name
        column = column or node.column + len("loop") + 1
        if not self.current_scope.contains_locally(name):
            # 0.20.0 (البند 1): الجمل كلها في دوال، فثابت المستوى الأعلى لا يحجبه متغير حلقة بصمت
            # (كما لا يحجبه إسناد: assignment_symbol يرجع الثابت)
            symbol = self.assignment_symbol(name, node)
            if symbol is not None and symbol.is_const:
                self.report(
                    f"the constant '{name}' cannot be used as the loop variable", node,
                    hint="constants do not change after they are defined; pick another name for the loop variable.",
                    length=len(name), column=column,
                )
            return
        existing = self.current_scope.lookup(name)
        # 0.20.0 (البند 5): معامل للقراءة لا يصلح متغير حلقة (الحلقة تسند إليه كل دورة)
        self.check_place_writable(name, node, "it cannot be the loop variable", length=len(name), column=column)
        if existing.is_const:
            self.report(
                f"the constant '{name}' cannot be used as the loop variable", node,
                hint="constants do not change after they are defined; pick another name for the loop variable.",
                length=len(name), column=column,
            )
        elif UNKNOWN not in (existing.type, elem_type) and existing.type != elem_type:
            self.report(
                f"the loop variable '{name}' was defined earlier with the type '{type_to_arabic(existing.type)}' and cannot take items of type '{type_to_arabic(elem_type)}'", node,
                hint="pick another name for the loop variable.",
                length=len(name), column=column,
            )

    def visit_BreakNode(self, node):
        if self.loop_depth == 0:
            self.raise_error(
                "'stop' cannot be used outside a loop", node,
                hint="it is only used inside a 'loop'.", length=len("stop"),
            )
        return None

    def visit_ContinueNode(self, node):
        if self.loop_depth == 0:
            self.raise_error(
                "'skip' cannot be used outside a loop", node,
                hint="it is only used inside a 'loop'.", length=len("skip"),
            )
        return None

    def visit_SwitchNode(self, node):
        try:
            target_type = self.analyze_value(node.expr)
            is_tagged = is_enum(target_type) and lang_types.is_tagged_union(target_type[1])
            if not is_tagged and is_aggregate_like(target_type):
                self.raise_error(
                    f"the type '{type_to_arabic(target_type)}' cannot be used in 'match'",
                    node.expr,
                    hint="'match' works with integers, strings, characters, booleans and tagged unions.",
                )
            if lang_types.is_float_type(target_type):
                self.raise_error(
                    f"the fraction type '{type_to_arabic(target_type)}' cannot be used in 'match'", node.expr,
                    hint="equality of fractions is not dependable; compare with 'if' and a range (like:  if x > 1.4 and x < 1.6). 'match' works with integers, strings, characters and booleans.",
                )
        except CompilerError as e:
            self.errors.append(e)
            target_type = UNKNOWN
            is_tagged = False

        seen_default = False
        seen_patterns = {}
        is_tagged = is_enum(target_type) and lang_types.is_tagged_union(target_type[1])
        enum_name = target_type[1] if is_tagged else None
        members_list = lang_types.ENUMS.get(enum_name, []) if is_tagged else []

        for case in node.cases:
            if case.is_default:
                if seen_default:
                    self.report("the default branch 'case _' is repeated", case, hint="only one default branch is allowed.")
                seen_default = True
            for pattern in case.patterns:
                if isinstance(pattern, TaggedUnionPatternNode):
                    # نمط تعداد موسوم: تحقق من الاسم والعضو وعدد الروابط
                    case.sem_tu_bindings = [(name, UNKNOWN) for name in pattern.bindings if name != "_"]    # إن فشل النمط
                    if target_type == UNKNOWN:
                        continue
                    if not is_tagged:
                        self.report(
                            f"the pattern 'case {pattern.enum_name}.{pattern.member_name}(...)' needs a tagged union but the expression is of type '{type_to_arabic(target_type)}'", pattern)
                        continue
                    if not self.enum_pattern_matches(pattern.enum_name, enum_name):
                        self.report(
                            f"the enum '{pattern.enum_name}' does not match the expression's enum '{enum_name}'", pattern,
                            length=len(pattern.enum_name))
                        continue
                    if pattern.member_name not in members_list:
                        self.report(
                            f"the enum '{enum_name}' has no member named '{pattern.member_name}'", pattern,
                            hint=did_you_mean(pattern.member_name, members_list),
                            length=len(pattern.member_name))
                        continue
                    idx = members_list.index(pattern.member_name)
                    payload = lang_types.member_payload(enum_name, idx)
                    if len(pattern.bindings) != len(payload):
                        self.report(
                            f"the member '{pattern.member_name}' in the enum '{enum_name}' has {len(payload)} fields but the case gave {len(pattern.bindings)}",
                            pattern, length=len(pattern.member_name))
                        continue
                    # علّم الحالة بالوسم والحقول للمولّد
                    pattern.sem_member_index = idx
                    pattern.sem_payload_types = payload
                    # الروابط المسمّاة تُضاف إلى النطاق في جسم الحالة
                    case.sem_tu_bindings = [
                        (bname, ft) for bname, (_, ft) in zip(pattern.bindings, payload)
                        if bname != "_"
                    ]
                    case.sem_tu_target_name = enum_name
                    case.sem_tu_member_index = idx
                    seen_patterns[("tu", enum_name, pattern.member_name)] = True
                else:
                    try:
                        generic = self.generic_enum_ctor(pattern) if is_tagged else None
                        if generic is not None and generic[2] is None and not self.enum_pattern_matches(generic[0], enum_name):
                            self.raise_error(f"the enum '{generic[0]}' does not match the expression's enum '{enum_name}'", pattern)
                        pt = self.bare_generic_member(pattern, target_type) or self.analyze_value(pattern)
                        # 0.19.0: match على error? — الحالات أخطاء، و«لاشيء» النجاح
                        error_case = target_type == ("opt", "error") and pt in ("error", "none")
                        if (target_type != UNKNOWN and pt != UNKNOWN and not error_case
                                and not (is_numeric(target_type) and is_numeric(pt))
                                and pt != target_type):
                            self.raise_error(
                                f"the case's type '{type_to_arabic(pt)}' does not match the expression's type '{type_to_arabic(target_type)}'",
                                pattern,
                            )
                    except CompilerError as e:
                        self.errors.append(e)
                    if isinstance(pattern, (StringNode, NumberNode, CharNode, BoolNode)):
                        pid = (type(pattern).__name__, pattern.value)
                        if pid in seen_patterns:
                            self.warn(
                                f"the value {pattern.value!r} is repeated in 'match'", pattern,
                                hint="only the first matching branch will run.",
                            )
                        seen_patterns[pid] = True

        if is_enum(target_type) and not seen_default:
            if is_tagged:
                # التعداد الموسوم: الاكتمال بالنمط اسم_تعداد.عضو(...)
                covered = set()
                for c in node.cases:
                    for p in c.patterns:
                        if isinstance(p, TaggedUnionPatternNode) and self.enum_pattern_matches(p.enum_name, enum_name):
                            if hasattr(p, "sem_member_index"):
                                covered.add(p.sem_member_index)
                        elif hasattr(p, "sem_enum_value") and p.sem_enum_value is not None:
                            covered.add(p.sem_enum_value[1])
                missing = [m for i, m in enumerate(members_list) if i not in covered]
            else:
                covered = {getattr(p, "sem_enum_value", (None, None))[1] for c in node.cases for p in c.patterns}
                missing = [m for i, m in enumerate(lang_types.ENUMS[target_type[1]]) if i not in covered]
            if missing:
                self.report(
                    f"the 'match' on the enum '{target_type[1]}' does not name: " + ", ".join(missing), node,
                    hint="name every member in a 'case', or add  case _:  for the rest.", length=len("match"))

        restrictions = None
        if target_type == "error" or target_type == ("opt", "error"):   # 0.19.0: match على error? كذلك
            restrictions = self.error_switch(node)

        # تحليل أجسام الحالات مع حقن روابط الحمولة في نطاق كل حالة
        if is_tagged or any(getattr(case, "sem_tu_bindings", None) for case in node.cases):
            self._analyze_tagged_union_branches(node.cases, may_skip=not seen_default and not self.covers_all(node),
                                                error_restrictions=restrictions)
        else:
            self.analyze_branches([case.body for case in node.cases], may_skip=not seen_default and not self.covers_all(node),
                                  error_restrictions=restrictions)
        return None

    def _analyze_tagged_union_branches(self, cases, may_skip, error_restrictions=None):
        """تحليل أجسام الحالات الموسومة مع إدخال روابط الحمولة في النطاق (نسخة من analyze_branches)."""
        before = set(self.assigned)
        outcomes = [before] if may_skip else []
        narrow_outcomes = []
        if may_skip:
            narrow_outcomes.append(dict(self.narrowing[-1]))
        saved_scope = self.current_scope
        siblings = self.Siblings(self, may_skip)
        for index, case in enumerate(cases):
            siblings.begin()
            self.assigned = set(before)
            # حقن روابط الحمولة في نطاق جسم الحالة
            tu_bindings = getattr(case, "sem_tu_bindings", [])
            if tu_bindings:
                self.current_scope = SymbolTable(parent=saved_scope)
                for bname, btype in tu_bindings:
                    self.current_scope.define(bname, Symbol(bname, btype))
                    self.assigned.add(bname)
                self.current_scope.bindings_only = True
            self.push_narrowing({})
            bindings = dict(self.error_bindings[-1])
            if error_restrictions and index < len(error_restrictions):
                bindings.update(error_restrictions[index])
            self.error_bindings.append(bindings)
            try:
                self.analyze_block(case.body)
            finally:
                self.pop_narrowing()
                self.error_bindings.pop()
                self.current_scope = saved_scope
            siblings.end(not self.terminates(case.body))
            if not self.terminates(case.body):
                outcomes.append(self.assigned)
                narrow_outcomes.append(self.last_block_narrowing)
        siblings.done()
        if outcomes:
            self.assigned = set.intersection(*outcomes)
        if narrow_outcomes:
            common = {k: v for k, v in narrow_outcomes[0].items()
                      if all(o.get(k) == v for o in narrow_outcomes[1:])}
            self.narrowing[-1].update(common)

    # ------------------------------------------------- مجموعات الأخطاء (0.11.0، القسم 2.7)

    def error_source(self, expr):
        """ما قد يفشل به تعبير !ن: ("func", اسم) لدالة ميم، و("names", مجموعة) لمدمجة، و("open",) لما لا يُعرف."""
        if isinstance(expr, FuncCallNode):
            builtin = resolve_builtin(expr.name, self.current_scope)
            if builtin is not None:
                names = getattr(builtin, "error_set", None)
                return ("names", frozenset(names)) if names is not None else ("open",)
            if expr.name in lang_types.ENUMS and not self.current_scope.contains_function(expr.name):
                return ("names", frozenset({"OutOfRange"}))         # لون(ن): العضو برقمه
            info = self.current_scope.get_function(expr.name) if self.current_scope.contains_function(expr.name) \
                else None
            if info is not None and not info.get("extern") and getattr(expr, "sem_indirect", None) is None:
                return ("func", expr.name)
        return ("open",)

    def returned_error_source(self, expr):
        """مصدر قيمة خطأ تُرجَع: خطأ.اسم، أو «خ» من والا (بقيد حالات)، أو خطأ بسياق على أحدهما."""
        if isinstance(expr, ErrorValueNode):
            return ("names", frozenset({expr.name})), None
        if isinstance(expr, VarNode) and expr.name in self.error_bindings[-1]:
            return self.error_bindings[-1][expr.name][:2]
        if isinstance(expr, FuncCallNode):
            source = self.error_source(expr)
            if source[0] == "names":
                return source, None                                 # _os_last_error() ونظائرها: مجموعتها
        return ("open",), None

    def contribute_error(self, source, restrict, node):
        func = self.current_func
        if func is None or not is_fallible(func["ret_type"]):
            return
        self.error_sources.setdefault(func["name"], {}).setdefault((source, restrict), (node, self.module_key()))

    def error_switch(self, node):
        """حالات على خطأ: تُسجَّل للفحص بعد التحليل، وقيد كل فرع لـ«خ» المرجَع منه (حاله خطأ.ا: يضيّقه إلى {ا})."""
        named = []
        for case in node.cases:
            named.append(frozenset(p.name for p in case.patterns if isinstance(p, ErrorValueNode)))
        expr = node.expr
        bound = isinstance(expr, VarNode) and expr.name in self.error_bindings[-1]
        source, restrict, desc = self.error_bindings[-1][expr.name] if bound else (
            ("open",), None, expr.name if isinstance(expr, VarNode) else "stderr")
        if source[0] == "unknown":              # نداء فيه خطأ ترجمة: لا يُقال عن مجموعته شيء
            return
        node.sem_error_switch = bound and not any(c.is_default for c in node.cases)
        self.error_switches.append((node, source, restrict, desc, self.module_key(),
                                    getattr(self, "unused_function_analysis", False)))
        if not bound:
            return None
        every = frozenset().union(*named) if named else frozenset()
        restrictions = []
        for case, names in zip(node.cases, named):
            narrowed = ("only", names) if not case.is_default else ("minus", every)
            restrictions.append({expr.name: (source, self.combine_restrict(restrict, narrowed), desc)})
        return restrictions

    def module_key(self):
        return self.module.key if self.module is not None else None

    def declared_error_set(self, name):
        """المجموعة المكتوبة في التوقيع (!{ا, ب} ن) أو None."""
        info = self.root_scope.functions.get(name) if hasattr(self.root_scope, "functions") else None
        fnode = (info or {}).get("node") if isinstance(info, dict) else None
        written = getattr(getattr(fnode, "return_type", None), "error_set", None)
        return frozenset(written) if written is not None else None

    @staticmethod
    def apply_restrict(restrict, is_open, names):
        if restrict is None:
            return is_open, names
        if restrict[0] == "only":
            return False, restrict[1] if is_open else names & restrict[1]
        if restrict[0] == "minus":
            return is_open, names - restrict[1]
        is_open, names = SemanticAnalyzer.apply_restrict(restrict[1], is_open, names)
        return SemanticAnalyzer.apply_restrict(restrict[2], is_open, names)

    def compute_error_sets(self):
        """نقطة ثابتة على رسم الاستدعاء: لكل دالة (مفتوحة؟، الأسماء)؛ والمعلنة بمجموعتها لمستدعيها."""
        sets = {name: (False, frozenset()) for name in self.error_sources}

        def resolve(source):
            if source[0] == "names":
                return False, source[1]
            if source[0] == "func":
                declared = self.declared_error_set(source[1])
                if declared is not None:
                    return False, declared
                return sets.get(source[1], (False, frozenset()))
            return True, frozenset()

        changed = True
        while changed:
            changed = False
            for name, contributions in self.error_sources.items():
                is_open, names = False, frozenset()
                for source, restrict in contributions:
                    o, n = self.apply_restrict(restrict, *resolve(source))
                    is_open, names = is_open or o, names | n
                if (is_open, names) != sets[name]:
                    sets[name] = (is_open, names)
                    changed = True
        self.inferred_error_sets = sets
        return resolve

    def check_error_sets(self):
        """بعد التحليل: المجموعات المعلنة تحوي ما يُستنتج (E0453)، وحالات على الأخطاء مكتملة (E0449–E0452)."""
        resolve = self.compute_error_sets()
        for name, contributions in self.error_sources.items():
            declared = self.declared_error_set(name)
            if declared is None:
                continue
            for (source, restrict), (node, module) in contributions.items():
                is_open, names = self.apply_restrict(restrict, *resolve(source))
                outside = sorted(names - declared)
                if outside:
                    self.enter_module(module)
                    self.report(
                        f"'{NAME_DISPLAY.get(name, name)}' may return the error '{outside[0]}', which is not in its declared set {{{', '.join(sorted(declared))}}}", node,
                        hint="handle it here:  value = f() iferr:   and then a block, with the error in err.")
        for node, source, restrict, desc, module, unused in self.error_switches:
            is_open, names = self.apply_restrict(restrict, *resolve(source))
            self.enter_module(module)
            errors_before = len(self.errors)
            mentioned = {}
            for case in node.cases:
                for pattern in case.patterns:
                    if isinstance(pattern, ErrorValueNode):
                        mentioned.setdefault(pattern.name, pattern)
            default = any(c.is_default for c in node.cases)
            if is_open:
                if not default:
                    self.report(f"the error set of '{desc}' is not known here: add  case _", node, length=len("match"),
                                hint="the error may be any name (a parameter, a field, or a function pointer), so  case _:  catches whatever is not named.")
                self.demote_unused(errors_before, unused)
                continue
            short = lambda n: n.rsplit(".", 1)[-1]                                  # noqa: E731  (وحدة.خطأ: الاسم كما يُكتب)
            listing = ", ".join(sorted(map(short, names))) if names else "nothing (it does not fail)"
            for error_name, pattern in mentioned.items():
                if error_name not in names:
                    self.report(f"'{desc}' does not return the error '{short(error_name)}'", pattern,
                                length=len("error.") + len(short(error_name)), hint=f"what it returns: {listing}")
            missing = sorted(names - set(mentioned))
            if missing and not default:
                self.report(f"the 'match' on the error of '{desc}' does not name: " + ", ".join(map(short, missing)), node, length=len("match"),
                            hint="add  " + (", ".join([f"case error.{short(m)}:" for m in missing if self.can_write_error(m)][:3]) + "  or  case _:"
                                             if any(self.can_write_error(m) for m in missing) else "case _:  for the errors that belong to another file"))
            elif default and not missing:
                # لا يصير خطأ مع --strict: حماية مما يُضاف لاحقاً
                self.warn_advisory(f"'case _' is never reached: every error of '{desc}' is named",
                                   next(c for c in node.cases if c.is_default),
                                   hint="remove it, or keep it for whatever may be added to the function later.",
                                   length=len("case"))
            self.demote_unused(errors_before, unused)

    def demote_unused(self, errors_before, unused):
        """في دالة لم تُستدعَ: ما بُلّغ هنا تحذير كبقية أخطائها (finalize)."""
        if not unused:
            return
        for e in self.errors[errors_before:]:
            self.warnings.append(CompilerError(
                f"(in a function that was never called) {e.message}", e.line, e.column, e.source_code or self.source_code,
                kind=PHASE_SEMANTIC, hint=e.hint, length=e.length, severity=SEVERITY_WARNING, notes=e.notes, file=e.file,
            ))
            self.warnings[-1].migration_fixes = e.migration_fixes     # الترحيل يصل الدوال غير المستدعاة أيضاً
        del self.errors[errors_before:]

    @staticmethod
    def combine_restrict(outer, inner):
        if outer is None:
            return inner
        return ("and", outer, inner)

    @staticmethod
    def describe_call(expr):
        """وصف التعبير الذي يفشل في الرسائل: اسم الدالة كما كتبه المستخدم ثم (...)."""
        if isinstance(expr, FuncCallNode):
            return f"{NAME_DISPLAY.get(expr.name, expr.name)}(...)"
        return "the expression"

    # ------------------------------------------------------------- الهياكل

    # ------------------------------- المقارنة المشتقة (0.20.0، البند 4 وقرار المالك 8)

    # '==' و'<' تلقائيتان لكل هيكل وتعداد: معجميتان على الحقول بترتيب التعريف.
    # '>' و'<=' و'>=' تُبنى من '<'، و'!=' من '=='؛ فحقلٌ واحد قابل للمقارنة يكفي للعوامل الستة.
    COMPARE_OPERATORS = {
        "==": ("eq", "==", False), "!=": ("eq", "==", False),
        "<": ("cmp", "<", False), ">": ("cmp", "<", True),
        "<=": ("cmp", "<", False), ">=": ("cmp", "<", False),
    }

    def type_supports(self, t, cap, seen=None):
        """
        هل للنوع قدرة المساواة ("eq") أو الترتيب ("cmp") أو التجزئة ("hash")؟
        المدمجة في جدول lang_types، والهيكل والصفّ بحقولهما حقلاً حقلاً، والتعداد بوسمه.
        """
        if t is None or t == UNKNOWN:
            return False
        key = lang_types.type_key(t)
        if key in lang_types.BUILTIN_CAPS:
            return cap in lang_types.BUILTIN_CAPS[key]
        if not (isinstance(t, tuple) and t and t[0] in ("struct", "enum")):
            return False       # قائمة ومصفوفة وقاموس وشريحة ومؤشر ودالة واختياري: لا تُقارن
        seen = set() if seen is None else seen
        if key in seen:
            return False       # دور في الأنواع: لا قدرة تُشتق منه
        seen = seen | {key}
        if t[0] == "enum":
            if not lang_types.is_tagged_union(t[1]):
                return True            # تعداد بلا حمولة: عدد صحيح، يُساوى ويُرتَّب ويُجزَّأ
            # الاتحاد الموسوم: المساواة والتجزئة بالوسم ثم حقول الحمولة حقلاً حقلاً (0.22.1: كانت بايتاتها، ففي النص عنوانه)، ولا ترتيب له
            return cap in ("eq", "hash") and all(self.type_supports(ft, cap, seen) for _name, ft in self.payload_fields(t))
        field_types = self.struct_field_types(t)
        if field_types is None:
            return False
        return all(self.type_supports(ft, cap, seen) for _name, ft in field_types)

    @staticmethod
    def payload_fields(t):
        """[(عضو.حقل، نوعه)] لكل حمولات الاتحاد الموسوم."""
        return [(f"{member}.{fname}", ftype) for index, member in enumerate(lang_types.ENUMS.get(t[1], ()))
                for fname, ftype in lang_types.member_payload(t[1], index)]

    def struct_field_types(self, t):
        """[(اسم الحقل، نوعه)] للهيكل أو الصفّ، أو None إن لم يُعرف تخطيطه."""
        name = t[1]
        if lang_types.is_tuple(t):
            names, types = lang_types.TUPLES[name]
            return list(zip(names, types))
        fields = self.current_scope.lookup_struct(name) or self.struct_table.get(name)
        if fields is None or "fields" not in fields:
            return None
        return [(f["name"], f["type"]) for f in fields["fields"]]

    def uncomparable_field(self, t, cap, seen=None):
        """أول حقل يمنع القدرة، (اسم الحقل، نوعه، اسم الهيكل)، أو None."""
        if not (isinstance(t, tuple) and t and (t[0] == "struct" or t[0] == "enum" and lang_types.is_tagged_union(t[1]))):
            return None
        seen = set() if seen is None else seen
        key = lang_types.type_key(t)
        if key in seen:
            return None
        seen = seen | {key}
        field_types = self.struct_field_types(t) if t[0] == "struct" else self.payload_fields(t)
        if field_types is None:
            return None
        for fname, ftype in field_types:
            if self.type_supports(ftype, cap, set(seen)):
                continue
            deeper = self.uncomparable_field(ftype, cap, seen)
            return deeper if deeper is not None else (fname, ftype, t[1])
        return None

    def written_compare(self, t, method):
        """دالة المقارنة التي كتبها المبرمج لهذا النوع (func == أو func <)، أو None."""
        for name, info in self.root_scope.functions.items():        # في أي ملف كُتبت (0.22.1: كانت دالة الوحدة تُهمل بصمت)
            specs = info.get("param_specs") or ()
            if (name == method or name.endswith("." + method)) and len(specs) == 2 and specs[0] == t:
                return info
        return None

    def compare_plan(self, t, method, node, plan=None, seen=None):
        """
        خطة المقارنة المشتقة: {(مفتاح النوع، اسم الدالة): اسم الدالة المكتوبة} لكل نوع مركّب يُقارَن
        داخلها. الحقل الذي كتب له المبرمج '==' أو '<' يُنادى، فلا يُشتق من تحته شيء.
        """
        plan = {} if plan is None else plan
        seen = set() if seen is None else seen
        if not (isinstance(t, tuple) and t and t[0] in ("struct", "enum")):
            return plan
        key = (lang_types.type_key(t), method)
        if key in seen:
            return plan
        seen.add(key)
        info = self.written_compare(t, method)
        if info is not None:
            self.instantiate(info, (t, t), node)
            plan[key] = info["node"].name
            return plan
        if t[0] == "struct" or lang_types.is_tagged_union(t[1]):
            for _name, ftype in (self.struct_field_types(t) or [] if t[0] == "struct" else self.payload_fields(t)):
                self.compare_plan(ftype, method, node, plan, seen)
                if method == "<":
                    # الترتيب المعجمي يسأل عن تساوي الحقل كذلك
                    self.compare_plan(ftype, "==", node, plan, seen)
        return plan

    def compare_operator(self, node, op, left_type, right_type):
        """
        مقارنة على نوع المبرمج: دالة مكتوبة إن وُجدت، وإلا الاشتقاق حقلاً حقلاً. يُعلَّق على
        العقدة ما يولّده المولّد. يرجع True إن حُسمت المقارنة، وإلا False ليُكمل المتصل تشخيصه.
        """
        entry = self.COMPARE_OPERATORS.get(op)
        if entry is None or left_type != right_type:
            return False
        if not (isinstance(left_type, tuple) and left_type and left_type[0] in ("struct", "enum")):
            return False
        cap, method, swap = entry
        key = lang_types.type_key(left_type)
        if cap == "eq" and lang_types.is_enum(left_type) and lang_types.is_tagged_union(left_type[1]) \
                and self.written_compare(left_type, method) is None \
                and any(getattr(side, "sem_enum_value", None) is not None for side in (node.left, node.right)):
            # x == Tree.leaf: عضو بلا حقول، فالوسم وحده يكفي ولو كان في غيره ما لا يُقارن (0.22.1)
            node.sem_compare_op = (op, "tag", left_type, None, swap)
            node.sem_compare_plan = {}
            return True
        # الدالة المكتوبة أولاً (دوال الملف مسجَّلة قبل تحليل الأجسام)، وإلا الاشتقاق حقلاً حقلاً
        if self.written_compare(left_type, method) is not None:
            written = self.written_compare(left_type, method)
            self.instantiate(written, (left_type, left_type), node)
            node.sem_compare_op = (op, method, left_type, written["node"].name, swap)
            node.sem_compare_plan = {}
            return True
        if self.type_supports(left_type, cap):
            self.derived.setdefault(key, set()).add(method)
            node.sem_compare_op = (op, method, left_type, None, swap)
            # خطة الحقول: الحقل الذي له دالة مكتوبة تُنادى، وما سواه يُشتق (المولّد يقرأ الخطة)
            node.sem_compare_plan = self.compare_plan(left_type, method, node)
            return True
        # خطأ ترجمة يسمّي الحقل المانع (قرار المالك 8)
        bad = self.uncomparable_field(left_type, cap) if cap == "eq" or left_type[0] == "struct" else None
        written = type_to_source(left_type) or type_to_arabic(left_type)
        base_op = "<" if cap == "cmp" else "=="
        if bad is not None:
            fname, ftype, owner = bad
            self.raise_error(
                f"'{type_to_arabic(left_type)}' cannot be compared with '{base_op}': the field '{fname}' of type "
                f"'{type_to_arabic(ftype)}' cannot be", node, length=len(op),
                hint=(f"the comparison of {'an enum with fields' if left_type[0] == 'enum' else 'a struct'} is derived field by field, and '{owner}.{fname}' has no "
                      f"comparison. compare the fields that do, one by one, or write  func {method}"
                      f"(a {written}, b {written}) bool"),
            )
        if lang_types.is_enum(left_type) and cap == "cmp":
            self.raise_error(
                f"'{type_to_arabic(left_type)}' is a tagged union: it is not ordered with '{op}'", node,
                length=len(op),
                hint=("a tagged union has no order between its members: compare with '==' or unpack both "
                      f"values with 'match', or write  func <(a {written}, b {written}) bool"),
            )
        return False

    # ------------------------------------------- الهياكل والتعدادات المعمَّمة (0.16.0)

    def register_generic_template(self, node, name, type_params, registry, what, dup_fmt):
        """يسجّل قالب هيكل أو تعداد معمَّم. لا نسخة تُولَّد حتى أول استعمال (design-generics 4)."""
        site = (node.line, node.column)
        first = self.struct_sites.setdefault(name, site)
        if first != site:
            # نص رسالة التكرار كما هو للهيكل (E0165) وللتعداد (E0103)
            self.raise_error(dup_fmt.format(name=name, line=first[0]), node, length=len(name))
        seen = set()
        # مواضع المعاملات (0.17.1): الرسالة تشير إلى المعامل المخطئ نفسه لا إلى أول السطر
        sites = getattr(node, "type_param_sites", None) or []
        for index, param in enumerate(type_params):
            at = node
            if index < len(sites):
                at = VarNode(param, line=sites[index][0], column=sites[index][1])
            if param in seen:
                self.raise_error(f"the type parameter '{param}' is repeated in the {what} '{name}'", at, length=len(param))
            seen.add(param)
            if param in ARABIC_TYPES or param in lang_types.TYPE_ALIASES:
                self.raise_error(
                    f"the type parameter '{param}' in the {what} '{name}' is named after a builtin type", at,
                    hint="name type parameters with a letter or a name that is not a builtin type (the convention: T, U, K).", length=len(param))
        registry[name] = {"type_params": list(type_params), "node": node,
                          "module": self.module.key if self.module is not None else None}
        return None

    def is_generic_name(self, name):
        return name in self.generic_struct_templates or name in self.generic_enum_templates

    def generic_instance_count(self, name):
        return sum(1 for key in self.generic_instances if key[0] == name)

    def check_generic_budget(self, name, node, what):
        """حد العمق (النسخ الذي لا ينتهي) وتحذير فوق 256 نسخة (س9، استشاري)."""
        if self.generic_depth >= GENERIC_DEPTH_LIMIT:
            self.raise_error(
                f"instantiating the generic {what} '{name}' never ends: every instance asks for one with a larger type (the depth limit is {GENERIC_DEPTH_LIMIT})", node, length=len(name),
                hint="the type grows with every instance. Make the recursive field pointer[Name[T]] with the same parameters, not with a type built from them.")
        count = self.generic_instance_count(name)
        if count >= GENERIC_INSTANCE_WARN and name not in self.generic_warned:
            self.generic_warned.add(name)
            self.warn(
                f"the generic {what} '{name}' passed {GENERIC_INSTANCE_WARN} instances", node,
                hint="every instance is separate code in the built file; cut down the type combinations if the output's size or the build time grows.",
                length=len(name))

    def generic_bindings(self, name, type_params, type_args, node, what):
        """يربط معاملات النوع بالأنواع الملموسة، ويرفض العدد المختلف."""
        if len(type_args) != len(type_params):
            need = noun_phrase(len(type_params), "type parameter")
            self.raise_error(
                f"the {what.removeprefix('the ')} '{name}' takes {need} ({', '.join(type_params)}), got {len(type_args)}",
                node, length=len(name),
                hint=f"write it with its parameters: {name}[{', '.join(type_params)}]")
        return dict(zip(type_params, type_args))

    def instantiate_generic_struct(self, name, type_args, node):
        """ينشئ (أو يعيد) نسخة الهيكل المعمَّم لهذه الأنواع: هيكل عادي باسم مشوَّه."""
        key = (name,) + tuple(type_args)
        existing = self.generic_instances.get(key)
        if existing is not None and self.current_scope.contains_struct(existing):
            return ("struct", existing)
        self.check_generic_budget(name, node, "the struct")
        template = self.generic_struct_templates[name]
        bindings = self.generic_bindings(name, template["type_params"], type_args, node, "the struct")
        mangled = mangle_generic(name, type_args)
        self.generic_instances[key] = mangled
        lang_types.GENERIC_INSTANCE_ARGS[mangled] = (name, tuple(type_args))
        tnode = template["node"]
        # الاسم يُسجَّل قبل حقوله كي يُكشف الهيكل الذي يذكر نفسه في نوع أحد حقوله
        sdef = {"fields": [], "node": tnode, "nodes": [tnode], "type": None,
                "module": template["module"], "name": mangled}
        self.current_scope.define_struct(mangled, sdef)
        self.struct_defs.append((mangled, sdef))
        saved_params, saved_defining = self.current_type_params, self.defining_struct
        self.current_type_params = set(template["type_params"])
        saved_bindings, self.type_param_bindings = self.type_param_bindings, {}
        self.generic_binding_stack.append(bindings)
        self.generic_depth += 1
        try:
            for field in tnode.fields:
                ftype = self.generic_field_type(mangled, field, bindings)
                sdef["fields"].append({"name": field.name, "type": ftype,
                                       "default": field.default, "node": field})
        finally:
            self.current_type_params, self.defining_struct = saved_params, saved_defining
            self.type_param_bindings = saved_bindings
            self.generic_binding_stack.pop()
            self.generic_depth -= 1
        self.finish_struct_type(mangled, sdef)
        self.instance_defaults(template, sdef, bindings)
        return ("struct", mangled)

    def instance_defaults(self, template, sdef, bindings):
        """القيم الافتراضية في هيكل معمَّم (0.22.1): لكل نسخة من الهيكل نسخة منها بأنواعها (q dynlist[T] = dynlist[T]()، وb Box[T] = Box.empty)."""
        from .ownership import mark_inner
        if all(info["default"] is None for info in sdef["fields"]):
            return
        saved = (self.current_scope, self.current_type_params, self.type_param_bindings, self.current_func)
        previous = self.enter_module(template["module"])
        self.current_scope, self.current_func = self.main_scope, None
        self.current_type_params, self.type_param_bindings = set(template["type_params"]), dict(bindings)
        try:
            for info in sdef["fields"]:
                if info["default"] is None:
                    continue
                value, ftype = copy.deepcopy(info["default"]), value_type(info["type"])
                val_type = self.analyze_expected(value, ftype)
                self.check_assignable(
                    ftype, val_type, value,
                    f"the default value of the field '{info['name']}' is of type '{type_to_arabic(val_type)}' but the field is of type '{type_to_arabic(ftype)}'")
                value.sem_own = "copy"
                mark_inner(value)
                info["default"] = value
        finally:
            self.enter_module(previous)
            self.current_scope, self.current_type_params, self.type_param_bindings, self.current_func = saved

    def instantiate_generic_enum(self, name, type_args, node):
        """ينشئ (أو يعيد) نسخة التعداد المعمَّم: تعداد عادي باسم مشوَّه في ENUMS وENUM_INFO."""
        key = (name,) + tuple(type_args)
        existing = self.generic_instances.get(key)
        if existing is not None and existing in lang_types.ENUMS:
            return ("enum", existing)
        self.check_generic_budget(name, node, "the enum")
        template = self.generic_enum_templates[name]
        bindings = self.generic_bindings(name, template["type_params"], type_args, node, "the enum")
        mangled = mangle_generic(name, type_args)
        self.generic_instances[key] = mangled
        lang_types.GENERIC_INSTANCE_ARGS[mangled] = (name, tuple(type_args))
        tnode = template["node"]
        values, previous = [], -1
        for given in tnode.values:
            previous = given if given is not None else previous + 1
            values.append(previous)
        lang_types.ENUMS[mangled] = [m for m, _l, _c in tnode.members]
        lang_types.ENUM_INFO[mangled] = {
            "values": values, "width": "i32",
            "is_tagged_union": any(bool(p) for p in tnode.payloads),
            "payloads": [],
        }
        saved_params = self.current_type_params
        self.current_type_params = set(template["type_params"])
        saved_bindings, self.type_param_bindings = self.type_param_bindings, {}
        self.generic_binding_stack.append(bindings)
        self.generic_depth += 1
        try:
            resolved = []
            for (member, m_line, m_col), payload in zip(tnode.members, tnode.payloads):
                fields = []
                for field_name, field_texpr in payload:
                    at = VarNode(field_name, line=m_line, column=m_col)
                    try:
                        ft = self.finalize_generic(
                            substitute_type_params(self.resolve_declared(field_texpr, at), bindings), at)
                    except CompilerError as e:
                        self.errors.append(e)
                        ft = UNKNOWN
                    fields.append((field_name, ft))
                resolved.append(fields)
            lang_types.ENUM_INFO[mangled]["payloads"] = resolved
        finally:
            self.current_type_params = saved_params
            self.type_param_bindings = saved_bindings
            self.generic_binding_stack.pop()
            self.generic_depth -= 1
        return ("enum", mangled)

    def finalize_generic(self, t, node):
        """بعد التعويض: كل ("generic", الاسم, وسائط) اكتملت وسائطه يصير نسخة ملموسة."""
        if not isinstance(t, tuple) or not t:
            return t
        if t[0] == "generic":
            base = t[1]
            args = [self.finalize_generic(a, node) for a in t[2:]]
            if any(not is_concrete(a) for a in args):
                return ("generic", base) + tuple(args)
            if base in self.generic_struct_templates:
                return self.instantiate_generic_struct(base, args, node)
            return self.instantiate_generic_enum(base, args, node)
        return (t[0],) + tuple(e if isinstance(e, int) else self.finalize_generic(e, node) for e in t[1:])

    def generic_field_type(self, mangled, field, bindings):
        """نوع حقل في نسخة: يُحلّ بمعاملات القالب ثم تُستبدل بالأنواع الملموسة."""
        if field.type_expr is None:
            self.report(f"the field '{field.name}' in the generic struct has no type", field,
                        hint=f"the fields of a generic struct are written with their types: {field.name} T", length=len(field.name))
            return UNKNOWN
        self.defining_struct = mangled
        self.element_context += 1
        try:
            raw = self.resolve_declared(field.type_expr, field)
        except CompilerError as e:
            self.errors.append(e)
            return UNKNOWN
        finally:
            self.defining_struct = None
            self.element_context -= 1
        ftype = self.finalize_generic(substitute_type_params(raw, bindings), field)
        if not is_concrete(ftype):
            self.raise_error(
                f"the type of the field '{field.name}' is not fully specified: '{field.type_expr}'", field,
                hint="write the item type, like:  list[T]   map[str, T]", length=len(str(field.type_expr)),
                column=field.type_expr.column)
        return ftype

    def enum_pattern_matches(self, pattern_name, enum_name):
        """
        اسم التعداد في نمط 'case': اسمه نفسه، أو — للمعمَّم — اسم قالبه بلا معاملات
        (حاله نتيجة.تم(ق) على قيمة من نتيجة[عدد64])، فالنمط يُقرأ كما كُتب التعريف.
        """
        if pattern_name == enum_name:
            return True
        return (pattern_name in self.generic_enum_templates
                and isinstance(enum_name, str) and enum_name.startswith(pattern_name + "["))

    def generic_enum_ctor(self, callee):
        """
        يتعرّف على بناء عضو في تعداد معمَّم: نتيجة.تم(...) أو نتيجة[عدد64].تم(...).
        يرجع (اسم التعداد، اسم العضو، تعابير أنواع صريحة أو None) أو None.
        """
        if not isinstance(callee, GetFieldNode):
            return None
        obj = callee.obj_expr
        if isinstance(obj, VarNode) and obj.name in self.generic_enum_templates \
                and self.current_scope.lookup(obj.name) is None:
            return obj.name, callee.field_name, None
        if isinstance(obj, GenericArgsNode) and obj.name in self.generic_enum_templates:
            return obj.name, callee.field_name, obj.type_exprs
        if isinstance(obj, IndexNode) and isinstance(obj.var_name, str) \
                and obj.var_name in self.generic_enum_templates \
                and self.current_scope.lookup(obj.var_name) is None:
            texpr = self.index_as_type(obj.index_expr)
            if texpr is not None:
                return obj.var_name, callee.field_name, [texpr]
        return None

    def analyze_generic_enum_ctor(self, node, callee, name, member, texprs):
        """بناء عضو تعداد معمَّم: يستنتج معاملات النوع من الحمولة، أو يأخذها صريحة، ثم ينسخ."""
        template = self.generic_enum_templates[name]
        tnode = template["node"]
        members = [m for m, _l, _c in tnode.members]
        if member not in members:
            self.raise_error(f"the enum '{name}' has no member named '{member}'", callee,
                             hint=did_you_mean(member, members), length=len(member))
        idx = members.index(member)
        payload = tnode.payloads[idx]
        if not payload:
            self.raise_error(f"the member '{member}' in the enum '{name}' has no payload: use it without brackets",
                             callee, length=len(member))
        if len(node.args) != len(payload):
            need = noun_phrase(len(payload), "argument")
            got = noun_phrase(len(node.args), "argument")
            self.raise_error(f"the member '{member}' in '{name}' needs {need}, got {got}", node,
                             length=len(member))
        if texprs is not None:
            type_args = self.generic_explicit_args(texprs, callee)
        else:
            type_args = self.infer_enum_args(node, name, member, payload, template, callee)
        enum_type = self.instantiate_generic_enum(name, type_args, node)
        mangled = enum_type[1]
        for arg, (_fn, ftype) in zip(node.args, lang_types.member_payload(mangled, idx)):
            self.analyze_expected(arg, ftype)
        node.sem_tagged_union_ctor = (mangled, idx)
        return enum_type

    @staticmethod
    def wanted_args(node, name):
        """معاملات النوع المعمَّم name من النوع المنتظر حيث كُتب البناء، أو None."""
        wanted = getattr(node, "sem_wanted", None)
        while is_optional(wanted) or is_fallible(wanted):
            wanted = wanted[1]
        if isinstance(wanted, tuple) and len(wanted) == 2 and wanted[0] in ("struct", "enum"):
            template, args = lang_types.GENERIC_INSTANCE_ARGS.get(wanted[1], (None, None))
            if template == name:
                return list(args)
        return None

    def bare_generic_member(self, node, expected=None):
        """
        عضو بلا حقول في تعداد معمَّم (0.22.1): Box.empty حيث يُنتظر Box[i64]، أو Box[i64].empty. يرجع نوعه، أو None إن لم يكن node
        من هذا الشكل. وحيث لا يُعرف النوع فخطأ يقول كيف يُكتب.
        """
        found = self.generic_enum_ctor(node)
        if found is None:
            return None
        name, member, texprs = found
        template = self.generic_enum_templates[name]
        members = [m for m, _l, _c in template["node"].members]
        if member not in members:
            self.raise_error(f"the enum '{name}' has no member named '{member}'", node, hint=did_you_mean(member, members), length=len(member))
        payload = template["node"].payloads[members.index(member)]
        if payload:
            self.raise_error(
                f"the member '{member}' in the tagged union '{name}' has a payload: build it with brackets, like "
                f"{name}.{member}({', '.join(fn for fn, _ft in payload)})", node, length=len(member))
        while is_optional(expected) or is_fallible(expected):
            expected = expected[1]
        if texprs is not None:
            enum_type = self.instantiate_generic_enum(name, self.generic_explicit_args(texprs, node), node)
        elif expected == UNKNOWN:
            return UNKNOWN                      # خطأ في غيره مُبلَّغ
        elif is_enum(expected) and expected[1].startswith(name + "["):
            enum_type = expected
        else:
            params = [str(p) for p in template["type_params"]]
            example = ", ".join(["i64", "str", "f64", "bool"][i % 4] for i in range(len(params)))
            self.raise_error(
                f"could not infer the type parameter '{params[0]}' in '{name}'", node, length=len(member),
                hint=f"'{member}' has no fields, and nothing here says which {name} it is. "
                     f"write the type: {name}[{example}].{member}   or   x {name}[{example}] = {name}.{member}")
        node.sem_enum_value = (enum_type[1], members.index(member))
        node.sem_type = enum_type
        return enum_type

    def infer_enum_args(self, node, name, member, payload, template, at):
        """يستنتج معاملات النوع من حمولة العضو المبنيّ: نتيجة.تم(5) يعطي ن = عدد64."""
        wanted = self.wanted_args(node, name)
        if wanted is not None:
            return wanted
        type_params = template["type_params"]
        bindings = {}
        saved = self.current_type_params
        self.current_type_params = set(type_params)
        saved_bindings, self.type_param_bindings = self.type_param_bindings, {}
        errors_before, warnings_before, fixes_before = len(self.errors), len(self.warnings), len(self.fixes)
        try:
            for arg, (_fn, field_texpr) in zip(node.args, payload):
                if self.is_empty_literal(arg):
                    continue        # [] و{} بلا عناصر لا تحددان معامل النوع
                try:
                    spec = self.resolve_declared(field_texpr, at)
                    actual = self.analyze_value(arg)
                except CompilerError:
                    continue
                if actual not in (UNKNOWN, None):
                    unify_type_params(spec, actual, bindings)
        finally:
            self.current_type_params = saved
            self.type_param_bindings = saved_bindings
            del self.errors[errors_before:]
            del self.warnings[warnings_before:]
            del self.fixes[fixes_before:]
        missing = [p for p in type_params if p not in bindings]
        if missing:
            shown = [(type_to_source(bindings[p]) or str(p)) if p in bindings else str(p) for p in type_params]
            self.raise_error(
                f"could not infer the type parameter '{missing[0]}' in '{name}'", node, length=len(member),
                hint=f"the payload of the member '{member}' does not settle it. Write the types explicitly: {name}[{', '.join(shown)}].{member}(...)")
        return [bindings[p] for p in type_params]

    def resolve_generic_type(self, texpr, base, node, column):
        """
        نوع معمَّم مكتوب: زوج[نص, عدد64]. وداخل دالة أو هيكل معمَّم قد يكون وسيطه معامل نوع
        (نتيجة[ن])، فيُترك مواصفةً غير ملموسة تُستبدل عند النسخ.
        """
        generic = self.generic_struct_templates.get(base) or self.generic_enum_templates[base]
        what = "the struct" if base in self.generic_struct_templates else "the enum"
        args = texpr.args
        if any(isinstance(a, int) for a in args):
            self.raise_error(f"the type parameters in '{texpr}' are types, not numbers", node,
                             length=len(str(texpr)), column=column)
        type_args = [self.resolve_declared(a, node) for a in args]
        self.generic_bindings(base, generic["type_params"], type_args, node, what)
        if self.generic_binding_stack:
            # داخل نسخة تُبنى الآن: معاملاتها معروفة، فـ عقدة[ن] في حقلها هي النسخة نفسها
            bindings = self.generic_binding_stack[-1]
            type_args = [substitute_type_params(t, bindings) for t in type_args]
        if any(not is_concrete(t) for t in type_args):
            # وسيطه معامل نوع: النوع يكتمل عند نسخ الدالة أو الهيكل الحاوي
            return ("generic", base) + tuple(type_args)
        if base in self.generic_struct_templates:
            return self.instantiate_generic_struct(base, type_args, node)
        return self.instantiate_generic_enum(base, type_args, node)

    def explicit_generic_call(self, callee):
        """
        يحسم الأقواس المربعة قبل الاستدعاء: اسم هيكل معمَّم ← معاملات نوع صريحة، وإلا فهرسة
        (design-generics 2.3، س1). يرجع (الاسم، تعابير الأنواع) أو None.
        """
        if isinstance(callee, GenericArgsNode):
            if callee.name in self.generic_struct_templates and self.current_scope.lookup(callee.name) is None:
                return callee.name, callee.type_exprs
            return None
        # نوع واحد: صندوق[عدد64](...) تأتي IndexNode بالاسم نصّاً وبالنوع تعبيراً
        if isinstance(callee, IndexNode) and isinstance(callee.var_name, str) \
                and callee.var_name in self.generic_struct_templates \
                and self.current_scope.lookup(callee.var_name) is None:
            texpr = self.index_as_type(callee.index_expr)
            if texpr is not None:
                return callee.var_name, [texpr]
        return None

    @staticmethod
    def index_as_type(expr):
        """تعبير الفهرسة مقروءاً نوعاً: عدد64 (VarNode) و قائمة[نص] (IndexNode) و نص؟. أو None."""
        if isinstance(expr, VarNode):
            return TypeExpr(expr.name, line=expr.line, column=expr.column)
        if isinstance(expr, TypeArgNode):
            return expr.texpr
        if isinstance(expr, IndexNode) and isinstance(expr.var_name, str):
            inner = SemanticAnalyzer.index_as_type(expr.index_expr)
            if inner is not None:
                return TypeExpr(expr.var_name, (inner,), line=expr.line, column=expr.column)
        return None

    def generic_explicit_args(self, texprs, node):
        """أنواع مكتوبة صريحة بين قوسين مربعين: زوج[نص, عدد64](...)."""
        args = []
        for texpr in texprs:
            args.append(self.resolve_declared(texpr, node))
        return args

    def analyze_generic_struct_init(self, node, name, args, explicit=None):
        """
        بناء هيكل معمَّم: زوج("عمر", 31) يستنتج [نص, عدد64] من قيم الحقول (design-generics 3)،
        و زوج[نص, عدد64](...) يكتبها صراحةً. ثم البناء كهيكل عادي بالاسم المشوَّه.
        """
        template = self.generic_struct_templates[name]
        type_params = template["type_params"]
        if explicit is not None:
            type_args = explicit
        else:
            type_args = self.infer_generic_args(node, name, args, template, type_params, "the struct")
        struct_type = self.instantiate_generic_struct(name, type_args, node)
        result = self.analyze_struct_init(node, struct_type[1], args)
        # الصيغة الصريحة تأتي CallExprNode: تُعلَّم ليبنيها المولّد هيكلاً لا استدعاءً غير مباشر
        if not isinstance(node, FuncCallNode):
            node.sem_generic_struct = name
        return result

    def infer_generic_args(self, node, name, args, template, type_params, what):
        """
        يستنتج معاملات النوع من قيم البناء بالتوحيد: الحقل 'اول ا' مع الوسيط "عمر" يعطي ا = نص.
        الوسائط تُحلَّل هنا بلا نوع متوقع، وتُعاد تحليلها بأنواع الحقول في البناء الفعلي.
        """
        wanted = self.wanted_args(node, name)
        if wanted is not None:
            return wanted
        fields = template["node"].fields
        bindings = {}
        saved = self.current_type_params
        self.current_type_params = set(type_params)
        saved_bindings, self.type_param_bindings = self.type_param_bindings, {}
        errors_before, warnings_before = len(self.errors), len(self.warnings)
        fixes_before = len(self.fixes)
        try:
            for field, (arg, arg_name) in zip(fields, zip(args, node.arg_names)):
                if arg_name is not None:
                    break           # القيم المسمّاة: ترتيبها ليس ترتيب الحقول؛ تُوحَّد أدناه
                if field.type_expr is None or self.is_empty_literal(arg):
                    continue        # [] و{} بلا عناصر لا تحددان معامل النوع (design-generics 2.4)
                try:
                    spec = self.resolve_declared(field.type_expr, field)
                    actual = self.analyze_value(arg)
                except CompilerError:
                    continue
                if actual not in (UNKNOWN, None):
                    unify_type_params(spec, actual, bindings)
            # القيم المسمّاة (اسم = قيمة): كل واحدة مع حقلها باسمه
            field_by_name = {f.name: f for f in fields}
            for arg, arg_name in zip(args, node.arg_names):
                if arg_name is None or arg_name not in field_by_name:
                    continue
                field = field_by_name[arg_name]
                if field.type_expr is None or self.is_empty_literal(arg):
                    continue
                try:
                    spec = self.resolve_declared(field.type_expr, field)
                    actual = self.analyze_value(arg)
                except CompilerError:
                    continue
                if actual not in (UNKNOWN, None):
                    unify_type_params(spec, actual, bindings)
        finally:
            self.current_type_params = saved
            self.type_param_bindings = saved_bindings
            # الاستنتاج تمرير استطلاعي: أخطاؤه وتحذيراته تظهر في البناء الفعلي بأنواع الحقول
            del self.errors[errors_before:]
            del self.warnings[warnings_before:]
            del self.fixes[fixes_before:]
        missing = [p for p in type_params if p not in bindings]
        if missing:
            shown = [(type_to_source(bindings[p]) or str(p)) if p in bindings else str(p) for p in type_params]
            self.raise_error(
                f"could not infer the type parameter '{missing[0]}' in '{name}'", node, length=len(name),
                hint=f"the values passed do not settle it (an empty list, say). Write the types explicitly: {name}[{', '.join(shown)}](...)")
        return [bindings[p] for p in type_params]

    def visit_StructDefNode(self, node):
        scope = self.current_scope
        name = node.struct_name
        if node.type_params:
            return self.register_generic_template(
                node, name, node.type_params, self.generic_struct_templates, "the struct",
                "the struct '{name}' is already defined (line {line})")
        # اسم الهيكل فريد في البرنامج كله (النوع يُعرف باسمه) ولو عُرّف داخل دالة
        site = (node.line, node.column)
        first = self.struct_sites.setdefault(name, site)
        if first != site:
            error = self.make_error(
                f"the struct '{name}' is already defined (line {first[0]})", node,
                hint="struct names are unique in the whole program even when they are defined inside different functions; pick another name.",
            )
            error.related = [related_position("first_definition", first[0], first[1], file=error.file, path=error.path)]
            raise error
        if scope.contains_struct(name):
            # التعريف نفسه في نسخة أخرى من دالته (تُحلَّل مرة لكل أنواع وسائطها): النوع هو هو، وتُعلَّق
            # الأنواع على القيم الافتراضية في هذه النسخة من الشجرة
            sdef = scope.get_struct(name)
            sdef["nodes"].append(node)
            self.annotate_struct_def(sdef)
            known = {f["name"]: f["type"] for f in sdef["fields"]}
            for field in node.fields:
                if field.default is not None:
                    fixes_before = len(self.fixes)
                    expected = known.get(field.name)
                    self.analyze_expected(field.default, expected if expected not in (None, UNKNOWN) else None)
                    del self.fixes[fixes_before:]
            return None
        self.warn_builtin_name(name, node, "the struct")
        # الحقول ذات القيمة الافتراضية في آخر الهيكل: ما يُترك عند الإنشاء بالترتيب هو الحقول الأخيرة
        field_names = [f.name for f in node.fields]
        for i, fname in enumerate(field_names):
            if fname in field_names[:i]:
                self.report(f"the field '{fname}' is repeated in the struct '{name}'", node)

        # الاسم يُسجَّل قبل حقوله كي يُكشف الهيكل الذي يذكر نفسه في نوع أحد حقوله
        sdef = {"fields": [], "node": node, "nodes": [node], "type": None,
                "module": self.module.key if self.module is not None else None}
        scope.define_struct(name, sdef)
        self.struct_defs.append((name, sdef))
        self.type_sites[name] = (sdef["module"], node)
        if node.c_layout:
            self.c_structs[name] = node.packed      # قبل حقوله: مؤشر[الاسم] نفسه حقل C
        if getattr(node, "opaque", False):
            self.opaque_structs.add(name)
        defaulted = None
        for field in node.fields:
            try:
                ftype = self.struct_field_type(name, field)
            except CompilerError as e:
                self.errors.append(e)
                ftype = UNKNOWN
            sdef["fields"].append({"name": field.name, "type": ftype, "default": field.default, "node": field})
            if field.default is not None:
                defaulted = defaulted or field
            elif defaulted is not None and field.type_expr is not None and not self.starts_at_zero(ftype):
                self.report(
                    f"the field '{field.name}' has no default value and comes after the field '{defaulted.name}', which has one",
                    field, hint="put the fields that have default values at the end of the struct, or give this field a default value.",
                )
            if node.c_layout and field.type_expr is None:
                self.report(f"the field '{field.name}' in the cstruct '{name}' has no type", field,
                            hint=f"a cstruct's fields are written with their types: {field.name} i32", length=len(field.name))
            elif node.c_layout and ftype not in (None, UNKNOWN):
                self.check_c_field(name, field, ftype)
        struct_type = self.finish_struct_type(name, sdef)
        return None

    def is_c_type(self, t):
        """نوع له تخطيط C: الأحجام الثابتة، عدد (int64_t)، كسر (double)، المؤشرات، مصفوفة منها، هيكل_سي."""
        if t in lang_types.NUMERIC_INFO or t == "rawptr":
            return True
        if is_pointer(t):
            return self.is_c_type(t[1])
        if isinstance(t, tuple) and t[0] == "array":
            return self.is_c_type(t[1])
        if lang_types.is_enum(t):
            return True             # التعداد عدد صحيح بعرضه (0.14.0): حقل في هيكل_سي كـ enum في C
        return isinstance(t, tuple) and t[0] == "struct" and t[1] in self.c_structs

    def check_c_field(self, struct_name, field, ftype):
        if not self.is_c_type(ftype):
            self.report(
                f"the field '{field.name}' in the cstruct '{struct_name}' is of type '{type_to_arabic(ftype)}': it has no layout in C",
                field,
                hint="a cstruct's fields are C types: i8..i32, u8..u64, i64 (int64_t), f64 and f32, pointer[...], raw_pointer and c_str, an array of those, and another cstruct. A str, a list, a map and a bool are not put in one.",
                column=field.type_expr.column if field.type_expr is not None else None,
                length=len(str(field.type_expr)) if field.type_expr is not None else None,
            )

    def struct_field_type(self, struct_name, field):
        """نوع حقل من تعريفه: المكتوب، أو (في الصيغة القديمة) نوع قيمته الافتراضية، أو None إن لم يُعرف بعد."""
        if field.type_expr is None:
            # الصيغة القديمة: النوع يُستنتج من القيمة الافتراضية، أو من أول إنشاء للهيكل
            if field.default is None:
                return None
            fixes_before = len(self.fixes)
            ftype = self.analyze_value(field.default)
            del self.fixes[fixes_before:]       # إصلاح السطر واحد: كتابة نوع الحقل (انظر untyped_field_error)
            self.untyped_field_error(struct_name, field, ftype)
            return ftype

        self.check_field_references(struct_name, field.type_expr, field, by_value=True)
        self.defining_struct = struct_name
        self.element_context += 1           # الحقول تقبل الأنواع ثابتة الحجم (القرار 12)
        try:
            ftype = self.resolve_declared(field.type_expr, field)
        finally:
            self.defining_struct = None
            self.element_context -= 1
        if ftype in ("void", "none"):
            self.raise_error(
                f"the field '{field.name}' cannot be of type '{type_to_arabic(ftype)}'", field,
                column=field.type_expr.column, length=len(str(field.type_expr)),
            )
        if not is_concrete(ftype):
            if is_kind_spec(ftype) and ftype[1] == "struct":
                hint = (f"the struct '{ftype[2]}' is defined with fields that have no types, so its type is not settled yet; "
                        "write its fields' types (or run --fix).")
            else:
                hint = "write the item type, like:  list[i64]  map[str, f64]  array[i64, 3]"
            self.raise_error(
                f"the type of the field '{field.name}' is not fully specified: '{field.type_expr}'", field,
                hint=hint, column=field.type_expr.column, length=len(str(field.type_expr)),
            )
        if field.default is not None:
            val_type = self.analyze_expected(field.default, value_type(ftype))
            self.check_assignable(
                value_type(ftype), val_type, field.default,
                f"the default value of the field '{field.name}' is of type '{type_to_arabic(val_type)}' but the field is of type '{type_to_arabic(ftype)}'",
            )
        return ftype

    def check_field_references(self, struct_name, texpr, field, by_value):
        """
        هيكل يذكر نفسه، أو هيكلاً معرَّفاً بعده، في نوع حقله: مقبول عبر قائمة أو قاموس (الحاوية مرجع)،
        وخطأ بالقيمة (مباشرة أو داخل مصفوفة) لأن حجم الهيكل يصير لا نهائياً أو غير معروف بعد.
        """
        args = getattr(texpr, "args", ())
        base = getattr(texpr, "base", texpr)
        if not args and by_value:
            if base == struct_name:
                self.raise_error(
                    f"the struct '{struct_name}' holds itself by value in the field '{field.name}' (its size would be infinite)",
                    field,
                    hint=f"to hold several use dynlist[{struct_name}]. for a link to one (a parent, the next one) keep all of them in one dynlist[{struct_name}] and keep the number of its place:  {field.name} i64 = -1",
                    column=texpr.column, length=len(struct_name),
                )
            if base in self.forward_structs and not self.current_scope.contains_struct(base):
                self.raise_error(
                    f"the struct '{base}' is defined after '{struct_name}' and is not held by value before it is defined", field,
                    hint=f"define '{base}' before '{struct_name}', or make the field pointer[{base}] or list[{base}].",
                    column=texpr.column, length=len(base),
                )
        inner_by_value = by_value and ARABIC_TYPES.get(base) == "array"
        for arg in args:
            if not isinstance(arg, int):
                self.check_field_references(struct_name, arg, field, inner_by_value)

    def untyped_field_error(self, struct_name, field, ftype):
        """حقل بلا نوع (أُزيل في 0.8.0): خطأ، وإصلاح يكتب النوع المستنتج (--fix)."""
        type_text = type_to_source(ftype) if ftype not in (None, UNKNOWN, "none", "void") else None
        example = f"{field.name} {type_text or 'the type'}" + (" = value" if field.default is not None else "")
        self.removed_form(
            f"the field '{field.name}' in the struct '{struct_name}' has no type", field,
            hint=f"write the field's type, like: {example}",
            length=len(field.name),
        )
        self.fixes.append({"module": self.module.key if self.module is not None else None, "line": field.line, "kind": "field", "name": field.name, "type": type_text})

    def finish_struct_type(self, name, sdef):
        """نوع الهيكل يتحدد حين تُعرف أنواع كل حقوله (فوراً، أو عند أول إنشاء في الصيغة القديمة)."""
        fields = sdef["fields"]
        if sdef["type"] is None and all(f["type"] is not None for f in fields):
            # النوع اسم الهيكل وحده (الاسم فريد في البرنامج)؛ الحقول في سجل الهياكل
            sdef["type"] = ("struct", name)
            self.annotate_struct_def(sdef)
        return sdef["type"]

    def annotate_struct_def(self, sdef):
        """الشجرة المنوَّعة: أسماء الحقول وأنواعها تُعلَّق على تعريف الهيكل (في كل نسخ دالته) ليقرأها المولّد."""
        if sdef["type"] is not None:
            layout = (tuple(f["name"] for f in sdef["fields"]), tuple(f["type"] for f in sdef["fields"]))
            # نسخة هيكل معمَّم: الاسم المشوَّه في sdef، لا اسم عقدة القالب (0.16.0)
            self.struct_table[sdef.get("name") or sdef["node"].struct_name] = layout
            for def_node in sdef["nodes"]:
                def_node.sem_struct = layout
                # جدول كل الهياكل (يكتمل بنهاية التحليل): تعريف قد يذكر هيكلاً يأتي بعده
                def_node.sem_struct_table = self.struct_table
                def_node.sem_c_structs = self.c_structs

    def struct_layout(self, struct_type):
        """(أسماء الحقول، أنواعها) لنوع هيكل، من سجل الهياكل."""
        fields = self.current_scope.get_struct(struct_type[1])["fields"]
        return tuple(f["name"] for f in fields), tuple(f["type"] for f in fields)

    def struct_mismatch_hint(self, target, value):
        """هيكلان مختلفان لا يحل أحدهما محل الآخر ولو تطابقت حقولهما (نوعية اسمية)."""
        def as_struct(t):
            if isinstance(t, tuple) and t and t[0] == "struct":
                return t[1], self.struct_layout(t)
            if is_kind_spec(t) and t[1] == "struct":
                sdef = self.current_scope.lookup_struct(t[2])
                return t[2], (self.struct_layout(sdef["type"]) if sdef and sdef["type"] else None)
            return None
        a, b = as_struct(target), as_struct(value)
        if a is None or b is None or a[0] == b[0]:
            return None
        if a[1] is not None and a[1] == b[1]:
            return (f"'{a[0]}' and '{b[0]}' are two different structs even when their fields match: a struct's type is its name, "
                    f"not the shape of its fields. Build the value with {a[0]}(...).")
        return f"'{a[0]}' and '{b[0]}' are two different structs and one does not stand in for the other."

    @staticmethod
    def arg_name_node(call, position):
        """موضع اسم الحقل في  اسم = قيمة  (لسهم رسالة الخطأ)."""
        line, column = call.arg_name_positions[position]
        return VarNode(call.arg_names[position], line=line, column=column)

    def opaque_by_value(self, name, node, column=None):
        """الهيكل المبهم (هيكل_سي بلا جسم، 0.14.0) بالقيمة: لا حقول له ولا حجم يعرفه ميم."""
        self.raise_error(
            f"the opaque struct '{name}' is not used by value: it has no fields and no size", node,
            hint=f"use it as a pointer: pointer[{name}], which comes from a C function, is passed to one, and is compared with nil; it is never dereferenced with deref and never indexed.",
            length=len(name), column=column,
        )

    def analyze_struct_init(self, node, name, args):
        if name in self.opaque_structs:
            self.opaque_by_value(name, node)
        sdef = self.current_scope.get_struct(name)
        made = ("struct", name)
        if (lang_types.is_slots(made) and args or lang_types.handle_item(made) is not None) and not self.in_slots_module():
            self.raise_error(f"a '{shown_type(made)}' is not made from its parts", node, length=1,
                             hint="it starts empty:  collections.Slots[Unit]()" if args and lang_types.is_slots(made) else "a handle comes from  h = append(units, item)")
        fields = sdef["fields"]
        arg_names = node.arg_names
        field_names = [f["name"] for f in fields]

        def fail(message, at, hint=None, length=None):
            for a in args:              # تُحلَّل الوسائط كلها كي تظهر أخطاؤها هي أيضاً
                try:
                    self.analyze_value(a)
                except CompilerError as e:
                    self.errors.append(e)
            self.raise_error(message, at, hint=hint, length=length)

        if len(args) > len(fields):
            if fields:
                fphrase = noun_phrase(len(fields), "field")
                vphrase = noun_phrase(len(args), "value")
                msg = f"the struct '{name}' has only {fphrase}, got {vphrase}"
                hint = "the fields: " + ", ".join(field_names)
            else:
                msg = f"the struct '{name}' has no fields, but values were passed to it"
                hint = "add fields to the struct's definition, or build it with no arguments."
            fail(msg, node, hint, len(name))

        # لكل حقل: رقم الوسيط الذي يملؤه. بالترتيب أولاً ثم بالأسماء (اسم = قيمة)
        field_arg = [None] * len(fields)
        seen_named = False
        for pos, (arg, arg_name) in enumerate(zip(args, arg_names)):
            if arg_name is None:
                if seen_named:
                    fail(
                        f"a value with no name after named values when building the struct '{name}'", arg,
                        "the values in order come first and the named ones after, like: " + f"{name}(value, field = value)",
                    )
                index = pos
            else:
                seen_named = True
                name_at = self.arg_name_node(node, pos)
                if arg_name not in field_names:
                    fail(
                        f"the struct '{name}' has no field named '{arg_name}'", name_at,
                        did_you_mean(arg_name, field_names, extra="the fields: " + ", ".join(field_names)),
                        len(arg_name),
                    )
                index = field_names.index(arg_name)
                if field_arg[index] is not None:
                    fail(
                        f"the field '{arg_name}' was given a value more than once when building the struct '{name}'", name_at,
                        "drop one of the two values: the field takes one value, in order or by name.", len(arg_name),
                    )
            field_arg[index] = pos

        was_pending = sdef["type"] is None
        # الوسائط تُحلَّل بترتيب كتابتها (وهو ترتيب تقييمها)، وكل قيمة تُنتظر بنوع حقلها
        arg_field = {pos: index for index, pos in enumerate(field_arg) if pos is not None}
        for pos, arg in enumerate(args):
            field = fields[arg_field[pos]]
            ftype = field["type"] if field["type"] is None else value_type(field["type"])
            val_type = self.analyze_expected(arg, ftype if ftype not in (None, UNKNOWN) else None)
            if ftype is None:
                # الصيغة القديمة بلا قيمة افتراضية: نوع الحقل هو نوع أول قيمة تُمرَّر له
                field["type"] = val_type
                field["inferred_at"] = node.line
                continue
            if val_type == UNKNOWN or ftype == UNKNOWN or is_assignable(ftype, val_type):
                continue
            hint = self.struct_mismatch_hint(ftype, val_type)
            if hint is None and field.get("inferred_at"):
                hint = (f"the field's type was inferred from the first time the struct was built (line {field['inferred_at']}). "
                        f"Write the type in the struct's definition to settle it yourself.")
            elif hint is None and field["node"].type_expr is None:
                hint = (f"the field's type was inferred from its default value. Write the type in the struct's definition, "
                        f"like: {field['name']} {type_to_source(val_type) or 'the type'} = ...")
            elif hint is None and ftype == "int" and val_type == "float":
                hint = "there is no automatic conversion from a fraction to an integer."
            self.raise_error(
                f"the value of the field '{field['name']}' is of type '{type_to_arabic(val_type)}' but the field in the struct '{name}' is of type '{type_to_arabic(ftype)}'",
                arg, hint=hint,
            )

        for index, field in enumerate(fields):
            if field_arg[index] is not None or field["default"] is not None or is_optional(field["type"]) or self.starts_at_zero(field["type"]):
                continue                        # الحقل ن؟ بلا قيمة يبدأ لاشيء (القسم 14.2)، ومصفوفة الأعداد بأصفار (0.25.0)
            self.raise_error(
                f"the field '{field['name']}' of the struct '{name}' has no default value and its value must be passed", node,
                hint=f"pass its value in order or by name ({name}({field['name']} = ...)), or give it a default value in the definition: {field['name']} {type_to_source(field['type']) or 'the type'} = ...",
                length=len(name),
            )

        struct_type = self.finish_struct_type(name, sdef)
        if was_pending and struct_type is not None:
            for field in fields:
                if field["node"].type_expr is None and field["default"] is None:
                    self.untyped_field_error(name, field["node"], field["type"])
        if struct_type is None or any(f["type"] == UNKNOWN for f in fields):
            return UNKNOWN
        # الشجرة المنوَّعة: لكل حقل رقم الوسيط الذي يملؤه (None: القيمة الافتراضية)
        node.sem_field_args = field_arg
        if name in lang_types.GENERIC_INSTANCE_ARGS:
            node.sem_defaults = [f["default"] for f in fields]
        return struct_type

    def visit_StructInitNode(self, node):
        if not self.current_scope.contains_struct(node.struct_name):
            self.raise_error(f"the struct '{node.struct_name}' is not defined", node, length=len(node.struct_name))
        t = self.analyze_struct_init(node, node.struct_name, node.args)
        return t

    def _struct_field(self, node, obj_type):
        # 0.20.0 (البند 6، قرار المالك): النزع الضمني للحقول وحده، والصيغة القديمة deref(p).f حُذفت
        if self.is_deref_call(node.obj_expr) and isinstance(obj_type, tuple) and obj_type[0] == "struct":
            self.raise_error(
                "'deref(pointer).field' was removed in 0.20.0: write 'pointer.field'", node,
                hint="a pointer to a struct gives its field directly: p.field, and it is written p.field = value.",
            )
        # الفك التلقائي: مؤشر إلى هيكل يُفك مرة واحدة عند الوصول إلى حقل (القرار يُعلَّق للمولّد)
        node.sem_deref = is_pointer(obj_type) and isinstance(obj_type[1], tuple) and obj_type[1][0] == "struct"
        if node.sem_deref:
            obj_type = obj_type[1]
        elif is_pointer(obj_type):
            self.raise_error(
                f"the pointer of type '{type_to_arabic(obj_type)}' has no fields", node,
                hint="dot access works on a pointer to a struct (and dereferences one level only); for anything else write deref(pointer).",
            )
        if lang_types.is_pending_generic(obj_type):
            # نسخة معمَّم لم تكتمل: أثر خطأ سابق (تعذّر استنتاج معامل النوع، E0506) بُلّغ في موضعه،
            # فلا رسالة ثانية هنا عن «نوع لا يملك حقولاً» (0.17.3)
            return UNKNOWN
        if not (isinstance(obj_type, tuple) and obj_type[0] == "struct"):
            self.raise_error(
                f"the type '{type_to_arabic(obj_type)}' has no fields", node,
                hint="dot access (value.field) is only for structs.",
            )
        if (lang_types.is_slots(obj_type) or lang_types.handle_item(obj_type) is not None) and not self.in_slots_module():
            shown = place_text(node.obj_expr) or "units"
            self.raise_error(f"what is inside a '{shown_type(obj_type)}' is not open from outside", node, length=len(node.field_name),
                             hint=f"go over it, and use its handles:  loop h, item in {shown}:   {shown}[h]   append({shown}, item)   remove({shown}, h)"
                             if lang_types.is_slots(obj_type) else "use the handle whole:  units[h]   contains(units, h)   h == other")
        names, types = self.struct_layout(obj_type)
        if node.field_name not in names:
            hint = did_you_mean(
                node.field_name, names,
                extra=("the available fields: " + ", ".join(names)) if names else None,
            )
            self.raise_error(
                f"the struct '{obj_type[1]}' has no field named '{node.field_name}'", node,
                hint=hint, length=len(node.field_name), column=node.column + 1,
            )
        return types[names.index(node.field_name)]

    def enum_type_name(self, expr):
        """اسم تعداد يُذكر وحده في موضع قيمة (لكل ل في لون)، لا متغير بالاسم نفسه؛ وإلا None."""
        if isinstance(expr, VarNode) and expr.name in lang_types.ENUMS and not self.current_scope.lookup(expr.name):
            return expr.name
        return None

    def enum_member(self, node):
        """لون.احمر: (اسم التعداد، الرقم) إن كان الطرف الأيسر اسم تعداد لا متغيراً، وإلا None."""
        obj = node.obj_expr
        if not isinstance(obj, VarNode) or obj.name not in lang_types.ENUMS or self.current_scope.lookup(obj.name):
            return None
        members = lang_types.ENUMS[obj.name]
        if node.field_name not in members:
            self.raise_error(
                f"the enum '{obj.name}' has no member named '{node.field_name}'", node,
                hint=did_you_mean(node.field_name, members, extra="its members: " + ", ".join(members)),
            )
        idx = members.index(node.field_name)
        payload = lang_types.member_payload(obj.name, idx)
        if payload:
            self.raise_error(
                f"the member '{node.field_name}' in the tagged union '{obj.name}' has a payload: build it with brackets, like {obj.name}.{node.field_name}({', '.join((fn for fn, _ft in payload))})",
                node, length=len(node.field_name),
                hint=f"the form is: {obj.name}.{node.field_name}({', '.join((fn + ' = ...' for fn, _ft in payload[:2]))}{'...' if len(payload) > 2 else ''})"
            )
        return obj.name, idx

    def visit_EnumDefNode(self, node):
        if self.current_func is not None:
            self.raise_error("'enum' is only at the top level of the file", node, length=len("enum"))
        if node.type_params:
            return self.register_generic_template(
                node, node.name, node.type_params, self.generic_enum_templates, "the enum",
                "the enum '{name}' is already defined (line {line})")
        if self.current_scope.contains_struct(node.name):
            self.raise_error(f"the name '{node.name}' is already defined as a struct", node, length=len("enum"))
        site = (node.line, node.column)
        first = self.struct_sites.setdefault(node.name, site)
        if first != site:
            self.raise_error(f"the enum '{node.name}' is already defined (line {first[0]})", node, length=len("enum"))
        if node.width is not None:
            width_name = lang_types.TYPE_ALIASES.get(str(node.width), str(node.width))
            if not lang_types.is_integer(ARABIC_TYPES.get(width_name)):
                self.report(f"the width of the enum '{node.name}' is an integer type with its size, not '{node.width}'", node,
                            hint="the width: i8 i16 i32 i64 u8 u16 u32 u64 (or byte):  enum Color: u8",
                            length=len(str(node.width)), column=getattr(node.width, "column", None))
        self.type_sites[node.name] = (self.module.key if self.module is not None else None, node)
        info = lang_types.ENUM_INFO.get(node.name, {"values": [], "width": "i32"})
        low, high = lang_types.int_bounds(info["width"])
        by_value = {}
        for (member, line, column), value in zip(node.members, info["values"]):
            at = VarNode(member, line=line, column=column)
            if not low <= value <= high:
                self.report(f"the value of the member '{member}' ({value}) is outside the range of '{type_to_arabic(info['width'])}' ({low} to {high})",
                            at, hint="widen the enum (enum Name: i64) or make the value smaller.", length=len(member))
            elif value in by_value:
                self.report(f"the value {value} is repeated in the enum '{node.name}': the members '{by_value[value]}' and '{member}'", at,
                            hint="every member has a different value; a member with no value takes the previous one's value + 1.", length=len(member))
            by_value.setdefault(value, member)
        seen = set()
        for name, line, column in node.members:
            if name in seen:
                self.report(f"the member '{name}' is repeated in the enum '{node.name}'", VarNode(name, line=line, column=column),
                            length=len(name))
            seen.add(name)
        # الحمولة (0.15.0): تحليل أنواع الحقول وتسجيلها في ENUM_INFO
        if lang_types.is_tagged_union(node.name):
            if node.width is not None:
                self.report(f"the tagged union '{node.name}': a width is not given for a tagged union (its tag is always i64)",
                            node, length=len(str(node.width)), column=getattr(node.width, "column", None))
            resolved_payloads = []
            for (member, m_line, m_col), payload in zip(node.members, node.payloads):
                resolved_fields = []
                field_names_seen = set()
                for field_name, field_type_expr in payload:
                    at = VarNode(field_name, line=m_line, column=m_col)
                    if field_name in field_names_seen:
                        self.report(f"the field name '{field_name}' is repeated in the payload of the member '{member}'", at,
                                    length=len(field_name))
                    field_names_seen.add(field_name)
                    self.defining_struct = node.name        # هيكل معرَّف بعد التعداد كذلك، كما في حقول الهيكل (0.25.0)
                    try:
                        ft = self.resolve_declared(field_type_expr, at)
                    except CompilerError as e:
                        self.errors.append(e)
                        ft = UNKNOWN
                    finally:
                        self.defining_struct = None
                    # لا تعداد موسوم بالقيمة (يجب استعمال مؤشر)
                    if (isinstance(ft, tuple) and ft[0] == "enum" and ft[1] == node.name
                            and not lang_types.is_tagged_union(ft[1])):
                        pass  # هذا التعداد البسيط
                    elif (isinstance(ft, tuple) and ft[0] == "enum" and ft[1] == node.name):
                        self.report(
                            f"the tagged union '{node.name}' does not name itself by value: use dynlist[{node.name}]",
                            at, length=len(field_name))
                        ft = UNKNOWN
                    if ft != UNKNOWN:
                        resolved_fields.append((field_name, ft))
                resolved_payloads.append(resolved_fields)
            lang_types.ENUM_INFO[node.name]["payloads"] = resolved_payloads
        else:
            lang_types.ENUM_INFO[node.name]["payloads"] = [[] for _ in node.members]
        return None

    def visit_GetFieldNode(self, node):
        member = self.enum_member(node)
        if member is not None:
            node.sem_enum_value = member
            return ("enum", member[0])
        generic = self.bare_generic_member(node)
        if generic is not None:
            return generic
        obj_type = self.analyze_value(node.obj_expr)
        if obj_type == UNKNOWN:
            return UNKNOWN
        t = value_type(self._struct_field(node, obj_type))      # حقل بحجم ثابت يُقرأ عدداً أو كسراً
        node.sem_declared, node.sem_unwrap = t, False
        if is_optional(t):
            node.obj_expr.sem_type = obj_type
            key, _declared = self.place_key(node)
            narrowed = self.narrowing[-1].get(key) if key is not None else None
            if narrowed is not None:
                node.sem_unwrap = True      # بعد t.due != nil (0.22.0)
                return narrowed
        return t

    def visit_SetFieldNode(self, node):
        # 0.20.0 (البند 5): الكتابة في حقل معامل للقراءة خطأ
        self.check_place_writable(node.obj_expr, node, f"writing into its field '{node.field_name}' changes it",
                                  through=True)
        obj_type = self.analyze_value(node.obj_expr)
        self.check_not_fixed(GetFieldNode(node.obj_expr, node.field_name), node, f"writing the field '{node.field_name}' changes what is in it")
        field_hint = None
        struct_type = obj_type[1] if is_pointer(obj_type) else obj_type
        if isinstance(struct_type, tuple) and struct_type[0] == "struct":
            names, types = self.struct_layout(struct_type)
            if node.field_name in names:
                field_hint = value_type(types[names.index(node.field_name)])
        val_type = self.analyze_expected(node.value_expr, field_hint)
        if UNKNOWN in (obj_type, val_type):
            return None
        field_type = value_type(self._struct_field(node, obj_type))
        self.check_assignable(
            field_type, val_type, node.value_expr,
            f"the value's type '{type_to_arabic(val_type)}' does not match the type of the field '{node.field_name}', which is '{type_to_arabic(field_type)}'",
            holder=("field", node.field_name),
        )
        name, fields = self.field_path(node.obj_expr)
        self.place_written(GetFieldNode(node.obj_expr, node.field_name))
        if name is not None:
            self.forget_place(name, fields + (node.field_name,))
            if is_optional(field_type) and val_type not in ("none", UNKNOWN) and not is_optional(val_type):
                key, _t = self.place_key(GetFieldNode(node.obj_expr, node.field_name))
                if key is not None:
                    self.narrowing[-1][key] = field_type[1]
        return None

    # ------------------------------------------------------------- الدوال

    def visit_FuncDefNode(self, node):
        scope = self.current_scope
        if scope.contains_function(node.name):
            self.warn(
                f"the function '{node.name}' was defined again",
                node, hint="the newer definition will be used for the calls that follow it.",
                length=len(node.name),
            )
        if scope.contains_struct(node.name):
            self.report(f"the name '{node.name}' is already used for a struct", node, length=len(node.name))
        self.warn_builtin_name(node.name, node, "the function")
        if node.unsafe:
            self.forbid_when_no_unsafe("a danger function 'danger func'", node, length=3)
            self.note_unsafe_site("function", node)

        self.current_type_params = set(node.type_params)
        self.type_param_bindings = {}
        param_specs = []
        seen = []
        for pname, ptype in node.params:
            if pname in seen:
                self.report(f"the parameter name '{pname}' is repeated in the function '{node.name}'", node)
            seen.append(pname)
            if not self.in_std_module():
                self.warn_type_name(pname, node, "the parameter")
            try:
                pcol = getattr(ptype, "column", None)
                spec = self.resolve_declared(ptype, node, column=pcol)
                if spec in ("void", "none"):
                    self.raise_error(
                        f"the type of the parameter '{pname}' cannot be '{type_to_arabic(spec)}'", node,
                        length=len(ptype), column=pcol,
                    )
            except CompilerError as e:
                self.errors.append(e)
                spec = UNKNOWN
            param_specs.append(spec)

        ret_type = UNKNOWN
        try:
            rcol = getattr(node.return_type, "column", None) or self.return_type_column(node)
            self.allow_fallible_type = True
            try:
                spec = self.resolve_declared(node.return_type, node, column=rcol)
            finally:
                self.allow_fallible_type = False
            if spec == "none":
                self.raise_error(
                    "the return type 'nil' is not supported: a function that returns nothing is written with no return type", node,
                    length=len(node.return_type), column=rcol,
                )
            ret_type = spec
        except CompilerError as e:
            self.errors.append(e)
        finally:
            self.current_type_params = set()
            self.type_param_bindings = {}

        info = {
            "node": node,
            "param_specs": param_specs,
            "ret_type": ret_type,
            "instances": {},
            "module": self.module.key if self.module is not None else None,     # الملف الذي عُرّفت فيه
        }
        scope.define_function(node.name, info)
        self.function_infos.append(info)

        if ret_type not in ("void", UNKNOWN, ("fallible", "void")) and not self.always_returns(node.body):
            self.warn(
                f"the function '{node.name}' may end without returning a value",
                node,
                hint="add 'return value' at the end of the function and on every path through the conditions.",
                length=len(node.name),
            )
        return None

    def visit_ExternFuncNode(self, node):
        """خارجي "m" داله جذر(س كسر) كسر باسم "sqrt": دالة من مكتبة C بتوقيع أنواعه أنواع C."""
        name = node.name
        if self.current_func is not None:
            self.raise_error("an 'extern' declaration is only at the top level of the file, not inside a function", node,
                             length=len("extern"))
        if not self.allow_ffi and not (self.module is not None and self.module.is_std):
            self.raise_error(
                "an 'extern' declaration is refused by the --no-ffi option", node,
                hint="extern functions are called without the compiler checking what they do; use the standard library's modules, or run without --no-ffi if you trust the program.",
                length=len("extern"),
            )
        scope = self.current_scope
        if scope.contains_function(name) or scope.contains_struct(name):
            self.raise_error(f"the name '{name}' is already defined", node, length=len("extern"))
        self.warn_builtin_name(name, node, "the function")

        def c_type(texpr, what, is_return):
            text = str(texpr)
            if text == "str_or_nil":
                self.raise_error("the type 'str_or_nil' was removed: write str?", node,
                                 hint="since 0.11.0 a string that may be NULL has the type str? in parameters and returns; and a str is never nil.",
                                 length=len(text), column=getattr(texpr, "column", None))
            if text in REMOVED_TYPE_NAMES:
                self.resolve_declared(texpr, node)      # E0456 (أو قبوله مؤقتاً في الترحيل)
                text = REMOVED_TYPE_NAMES[text]
            entry = None if getattr(texpr, "args", ()) and not getattr(texpr, "optional", False) \
                else ("void", {"c": "void"}) if text == "void" else EXTERN_TYPES.get(text)
            if getattr(texpr, "function", False) and not is_return:
                # استدعاء عكسي: داله(أنواع C) نوع_C — يُمرَّر إليه اسم دالة ميم مباشرة (مولّد الكود يلفّها بتوقيع C)
                *cparams, cret = texpr.args
                pspecs = [c_type(p, f"the parameter of the function passed in {what}", is_return=False) for p in cparams]
                rspec = c_type(cret, f"the return of the function passed in {what}", is_return=True)
                for (_, spec), written in zip(pspecs + [rspec], list(cparams) + [cret]):
                    if spec["c"] == "str" or (spec.get("nullable") or spec.get("owned")):
                        self.raise_error(
                            f"the type '{written}' in a function passed to C is not supported", node,
                            hint="the callback types: the integers with their widths, f64, f32, bool, raw_pointer, c_str, pointer[a C type], and no return type when it returns nothing. A str is passed as c_str.",
                            length=len(str(written)), column=getattr(written, "column", None))
                lang = ("func", tuple(t for t, _ in pspecs), rspec[0])
                entry = (lang, {"c": "fn", "params": [dict(sp, written=str(w)) for (_, sp), w in zip(pspecs, cparams)],
                                "ret": dict(rspec[1], written=str(cret)), "type": lang})
            if entry is None and getattr(texpr, "base", None) == "pointer":
                # مؤشر[هيكل_سي] ومؤشر[عدد32]...: العنوان يمرّ كما هو (C تقرأ وتكتب بتخطيطه)
                self.element_context += 1
                try:
                    target = self.resolve_declared(texpr, node)
                except CompilerError:
                    target = None
                finally:
                    self.element_context -= 1
                if target is not None and is_pointer(target) and self.is_c_type(target[1]):
                    entry = (target, {"c": "ptr", "type": target})
            bad = None
            base = getattr(texpr, "base", None)
            if entry is None and getattr(texpr, "fields", None) is not None:
                base, text = "()", str(texpr)       # الصف هيكل بلا اسم: القاعدة نفسها
            if entry is None and (base == "()" or (not getattr(texpr, "args", ()) and base
                                                    and self.current_scope.contains_struct(base))):
                # الهيكل بالقيمة (0.14.0، design-types-survey القرار 8): C تمرّره بقواعد ABI لا يكتبها المجمّع بعد
                # (هيكل {عدد32, عدد32} يعود في سجل واحد، فالتوقيع الساذج يعطي نتيجة خاطئة صامتة)؛ فخطأ واضح
                self.raise_error(
                    f"the struct '{text}' by value in {what} of the extern function '{name}': Meem does not pass structs to C by value",
                    node,
                    hint=f"pass a pointer to it: pointer[{text}], with a C layout (cstruct). And if a C function takes it or returns it by value, write it a small wrapper in C that takes a pointer and writes into it.",
                    length=len(text), column=getattr(texpr, "column", None),
                )
            if entry is None:
                bad = "is not passed to C"
            elif entry[1]["c"] == "void" and not is_return:
                bad = "for the return only"
            elif entry[1].get("owned") and not is_return:
                bad = "for the return only"
            if bad:
                self.raise_error(
                    f"the type '{text}' in {what} of the extern function '{name}': {bad}", node,
                    hint="the types of an extern function's signature: " + ", ".join(EXTERN_TYPES)
                         + ", and pointer[a C type] (cstruct, i32...)",
                    length=len(text), column=getattr(texpr, "column", None),
                )
            return entry

        seen, lang_types, c_params = [], [], []
        try:
            for pname, ptype in node.params:
                if getattr(ptype, "by_ref", False):
                    # 0.20.0 (البند 5): «&» استعارة في لغة ميم، وC لا تعرفها: إليها يُمرَّر مؤشر صريح
                    self.raise_error(
                        f"the parameter '{pname}' of the extern function '{name}' is not written '&'", node,
                        hint=f"a C function takes a pointer: {pname} pointer[{ptype}].",
                        length=len(pname),
                    )
                if pname in seen:
                    self.raise_error(f"the parameter name '{pname}' is repeated in the function '{name}'", node)
                seen.append(pname)
                lang_type, spec = c_type(ptype, f"the parameter '{pname}'", is_return=False)
                lang_types.append(lang_type)
                c_params.append(dict(spec, name=pname, written=str(ptype)))
            ret_lang, ret_spec = c_type(node.return_type, "the return type", is_return=True)
        except CompilerError:
            # التصريح المرفوض يبقى معرَّفاً بأنواع مجهولة: استدعاؤه لا يعطي «غير معرّف» أثراً للخطأ الأول (6.4)
            scope.define_function(name, {
                "node": node, "extern": True, "poisoned": True, "param_specs": [UNKNOWN] * len(node.params),
                "ret_type": UNKNOWN, "instances": {}, "module": self.module.key if self.module is not None else None,
            })
            raise
        # الشجرة المنوَّعة: توقيع C للمولّد
        node.sem_extern = {"params": c_params, "ret": dict(ret_spec, written=str(node.return_type)),
                           "param_types": tuple(lang_types), "ret_type": ret_lang}
        scope.define_function(name, {
            "node": node, "extern": True, "param_specs": lang_types, "ret_type": ret_lang, "instances": {},
            "module": self.module.key if self.module is not None else None,
        })
        return None

    def analyze_extern_call(self, node, info):
        name = node.name
        fnode = info["node"]
        if info.get("poisoned"):
            for a in node.args:
                self.analyze_value(a)
            return UNKNOWN
        specs = info["param_specs"]
        arg_types = [self.analyze_expected(a, spec) for a, spec in zip(node.args, list(specs) + [None] * len(node.args))]
        if len(node.args) != len(specs):
            sig = ", ".join(f"{p} {t}" for p, t in fnode.params)
            need = ("needs no arguments" if not specs else
                    "needs " + noun_phrase(len(specs), "argument"))
            got = ("none" if not node.args else
                   noun_phrase(len(node.args), "argument"))
            returns = "" if str(fnode.return_type) == "void" else f" {fnode.return_type}"     # 0.20.1
            self.raise_error(
                f"the function '{name}' {need}, got {got}", node,
                hint=f"the declaration: extern func {NAME_DISPLAY.get(name, name)}({sig}){returns}",
                length=len(name),
            )
        for (pname, ptype), spec, at, arg in zip(fnode.params, specs, arg_types, node.args):
            if is_function_type(spec) and getattr(arg, "sem_function", None) is None:
                self.raise_error(
                    f"the parameter '{pname}' in the extern function '{name}' is a function C will call: pass the name of a defined function directly",
                    arg, hint="the compiler generates a C-signature wrapper for every function passed by name; a variable holding a function is not wrapped.")
            if spec == "u64" and at == "int":
                # الأطوال عدد64 ومعاملات size_t طبيعي64 (design-numerics القسم 3ب): يُفحص أنه غير سالب عند التمرير
                arg.sem_cast = "u64"
                continue
            if at != UNKNOWN and not is_assignable(spec, at):
                hint = "there is no automatic conversion from a fraction to an integer." if (spec == "int" and at == "float") else None
                self.raise_error(
                    f"the argument for the parameter '{pname}' in the extern function '{name}' must be of type '{type_to_arabic(spec)}' ({ptype}) but '{type_to_arabic(at)}' was passed",
                    arg, hint=hint,
                )
        return info["ret_type"]

    def always_returns(self, stmts):
        for s in stmts:
            if isinstance(s, ReturnNode) or self.is_noreturn_call(s):
                return True
            # كتلة خطر: تُنفَّذ دائماً، فإرجاعها إرجاع الدالة (كان تحذيراً كاذباً E0266)
            if isinstance(s, UnsafeBlockNode) and self.always_returns(s.body):
                return True
            # «loop:» بلا stop لا تنتهي إلا بإرجاع (كان رفضاً زائداً E0266 حتى 0.21.0)
            if isinstance(s, WhileNode) and isinstance(s.condition, BoolNode) and s.condition.value and not self.can_stop(s.body):
                return True
            if isinstance(s, IfNode) and s.else_body:
                if self.always_returns(s.body) and self.always_returns(s.else_body):
                    return True
            # حالات فيها الفرع الافتراضي (أو تذكر كل أعضاء تعداد) وكل فروعها تُرجع
            if isinstance(s, SwitchNode) and self.covers_all(s):
                if all(self.always_returns(c.body) for c in s.cases):
                    return True
        return False

    def can_stop(self, stmts):
        """هل في جسم الحلقة stop لها هي؟ (stop داخل حلقة أعمق لتلك)"""
        for s in stmts or []:
            if isinstance(s, BreakNode):
                return True
            inner = [s.body] if isinstance(s, UnsafeBlockNode) else [s.body, s.else_body] if isinstance(s, IfNode) else \
                [c.body for c in s.cases] if isinstance(s, SwitchNode) else []
            if any(self.can_stop(body if isinstance(body, list) else [body]) for body in inner if body):
                return True
        return False

    def covers_error(self, switch):
        """
        حالات على خطأ: كل أنماطها «error.name» أو «nil»، وفيها حالة «nil» (0.19.0). واكتمال المجموعة
        يفحصه E0449/E0450 بعد التحليل، فلا تمرّ ناقصةً بلا رسالة.
        """
        patterns = [p for case in switch.cases for p in case.patterns]
        if not patterns or not any(isinstance(p, NoneNode) for p in patterns):
            return False
        return all(isinstance(p, (ErrorValueNode, NoneNode)) for p in patterns)

    def covers_enum(self, switch):
        """
        هل أنماط حالات كلها لتعداد واحد وتذكر كل أعضائه؟ (يُعرف من النص قبل التحليل)
        يقبل الشكلين: «لون.عضو» بلا حمولة، و«تعداد.عضو(ربط)» للاتحاد الموسوم (0.15.0)؛ وللمعمَّم
        يُقرأ اسم القالب فأعضاؤه هي أعضاء كل نسخه (0.17.0).
        """
        names, members = set(), set()
        for case in switch.cases:
            for p in case.patterns:
                if isinstance(p, TaggedUnionPatternNode):
                    names.add(p.enum_name)
                    members.add(p.member_name)
                elif isinstance(p, GetFieldNode) and isinstance(p.obj_expr, VarNode):
                    names.add(p.obj_expr.name)
                    members.add(p.field_name)
                else:
                    return False
        if len(names) != 1:
            return False
        enum = names.pop()
        all_members = lang_types.ENUMS.get(enum)
        if all_members is None:
            template = self.generic_enum_templates.get(enum)
            if template is None:
                return False
            all_members = [m for m, _line, _col in template["node"].members]
        return members >= set(all_members)

    def visit_DeferNode(self, node):
        """
        خاتمه جملة: الجملة تُحلَّل هنا في موضعها (أنواعها وأسماؤها كما هي الآن)، وتُنفَّذ عند الخروج من الكتلة.
        إسنادها لا يُعدّ إسناداً في هذا الموضع (لا يحدث إلا عند الخروج).
        """
        stmt = node.stmt
        if isinstance(stmt, BindNode):
            self.raise_error("a 'closure' gives no name to a place", stmt, length=len(stmt.var_name), hint="it runs when the block is left, and nothing comes after it.")
        if isinstance(stmt, AssignNode) and self.current_scope.lookup(stmt.var_name) is None:
            self.raise_error(
                f"the variable '{stmt.var_name}' is not defined: an assignment in 'closure' does not define a new variable", stmt,
                hint=f"define it before: {stmt.var_name} = ... and then closure {stmt.var_name} = ...", length=len(stmt.var_name),
            )
        before = set(self.assigned)
        try:
            self.analyze_statement(stmt)
        finally:
            self.assigned = before
        from .ownership import holds_dynamic, layouts
        if isinstance(stmt, FuncCallNode) and stmt.name == "free" and len(stmt.args) == 1 \
                and holds_dynamic(layouts(self), getattr(stmt.args[0], "sem_type", None)):
            return                      # closure free(q): lifetime.py تتبع ما في q حتى الخروج، فإرجاعها أو قيمة جديدة فيها صحيح
        self.defer_frames[-1].append((mentioned_names(stmt), node))
        return None

    @staticmethod
    def jumps_in(stmts):
        """ارجع وتوقف وتجاوز وجرّب في كتلة (لا في كتل والا متداخلة بأسمائها)."""
        found = []

        def walk(node):
            if isinstance(node, list):
                for n in node:
                    walk(n)
                return
            if isinstance(node, ReturnNode):
                found.append((node, "return"))
            elif isinstance(node, BreakNode):
                found.append((node, "stop"))
            elif isinstance(node, ContinueNode):
                found.append((node, "skip"))
            for value in getattr(node, "__dict__", {}).values():
                if isinstance(value, (list, ASTNode)):
                    walk(value)
        walk(stmts)
        return found

    def refers_to_memory(self, name):
        """قيمة المتغير تشير إلى ذاكرة قد تحررها الخاتمة أو تغيّرها (لا عدد ولا كسر ولا منطقي ولا رمز ولا نص)."""
        symbol = self.current_scope.lookup(name)
        return symbol is not None and symbol.type not in ("int", "float", "bool", "char", "str", UNKNOWN)

    def deferred_mention(self, name):
        """هل الاسم مذكور في خاتمه سابقة لم تُنفَّذ بعد (في كتلة جارية من الدالة الحالية)؟"""
        return any(name in names for frame in self.defer_frames for names, _ in frame)

    def visit_ReturnNode(self, node):
        func = self.current_func
        if func is None:
            # 0.20.0 (البند 1): لا جمل خارج الدوال، فلا «return err» في المستوى الأعلى كما كان في 0.19
            if node.value_expr is not None:
                self.analyze_value(node.value_expr)
            if node.error_expr is not None:
                self.analyze_value(node.error_expr)
            self.raise_error(
                "'return' cannot be used outside a function", node,
                hint="the program's statements live in  func main():  and 'return' belongs inside a function.", length=len("return"),
            )
        ret = func["ret_type"]
        if is_fallible(ret):
            return self.fallible_return(func, ret, node)
        if (isinstance(node.value_expr, VarNode) and self.deferred_mention(node.value_expr.name)
                and self.refers_to_memory(node.value_expr.name)):
            self.warn(
                f"'{node.value_expr.name}' is named in a 'closure' that runs after this return: it may return what you freed", node.value_expr,
                hint="a 'return' value is computed first and the closure runs after it. Return a copy, or leave the freeing to the caller.",
                length=len(node.value_expr.name),
            )
        if node.value_expr is None:
            if ret not in ("void", UNKNOWN):
                self.raise_error(
                    f"the function '{func['name']}' must return a value of type '{type_to_arabic(ret)}'", node,
                    hint="write:  return value", length=len("return"),
                )
            node.sem_ret_type = ret
            return None
        # النوع المتوقع للقيمة المرجعة: المصرّح به كاملاً، أو ما استُنتج من 'return' سابقة في هذه النسخة
        expected = func["node"].return_types.get(func["key"]) if isinstance(ret, tuple) and not is_optional(ret) else None
        if expected is None and isinstance(ret, tuple) and not is_optional(ret):
            expected = ret
        if expected is None and (ret in lang_types.NUMERIC_INFO or is_optional(ret)):
            expected = ret                          # الحرفية تتكيف مع نوع الإرجاع (ارجع 0 في دالة كسر64)
        vt = self.analyze_expected(node.value_expr, expected)
        if ret == "void":
            self.raise_error(
                f"the function '{func['name']}' has no return type and cannot return a value", node,
                hint=("the definition has no return type: write one after ')', or drop the value after 'return'."
                      if getattr(func.get("node"), "return_omitted", False) else
                      "change the return type in the function's definition, or drop the value after 'return'."), length=len("return"),
            )
        if ret == UNKNOWN or vt == UNKNOWN:
            return None
        if isinstance(ret, tuple) and not is_optional(ret):
            self.check_container_return(func, ret, vt, node)
            # الشجرة المنوَّعة: نوع إرجاع هذه النسخة من الدالة كما تحدّد عند هذه الجملة
            node.sem_ret_type = func["node"].return_types[func["key"]]
            return None
        self.check_assignable(
            ret, vt, node.value_expr,
            f"the returned value's type '{type_to_arabic(vt)}' does not match the declared return type '{type_to_arabic(ret)}' of the function '{func['name']}'",
        )
        node.sem_ret_type = ret
        return None

    @staticmethod
    def fallible_text(t):
        return "error?" if t[1] == "void" else f"({type_to_arabic(t[1])}, error?)"

    def old_return(self, func, inner, node):
        """return value, nil وreturn value, err وreturn nil (حتى 0.22): رسالة تدل على البديل. القيمة وحدها نجاح، والخطأ وحده فشل."""
        value = node.value_expr
        if inner == "void":
            if isinstance(value, NoneNode):
                self.raise_error("a function that returns 'error?' alone succeeds with no value: 'return nil' was removed in 0.23.0", value, length=len("nil"),
                                 hint="write  return  alone, or let the function reach its end.")
            return
        if not node.multi:
            return
        *values, last = value.elements
        fields = len(lang_types.TUPLES[inner[1]][0]) if lang_types.is_tuple(inner) else 1
        if fields > 1 and len(values) == 1 and isinstance(values[0], TupleNode) and len(values[0].elements) == fields \
                and not lang_types.is_tuple(lang_types.TUPLES[inner[1]][1][0]):
            values = values[0].elements         # return (a, b), nil
        if len(values) != fields:
            return
        known = [place_text(v) for v in values]
        shown = ", ".join(known) if all(known) else "value" if len(values) == 1 else ", ".join("abcdefgh"[:len(values)])
        if isinstance(last, NoneNode):
            self.raise_error("the 'nil' after the value was removed in 0.23.0: a value alone is success", last, length=len("nil"), hint=f"write:  return {shown}")
        t = self.analyze_value(last)
        if t in ("error", ("opt", "error")):
            self.raise_error("a function that fails returns its error alone", last, hint=f"write:  return {place_text(last) or 'error.Name'}")

    def fallible_return(self, func, ret, node):
        """
        ارجع في دالة ترجع (ن, error?) (0.23.0):
            return value            نجاح
            return a, b             نجاح بصف
            return err              فشل، والقيمة بتات صفرية لا تصل إلى أحد
            return                  في دالة ترجع error? وحده: نجاح
        """
        inner = ret[1]
        node.sem_ret_type = ret
        node.sem_error_return = False
        if node.value_expr is None:
            if inner not in ("void", UNKNOWN):
                self.raise_error(f"the function '{func['name']}' returns a value or an error", node, length=len("return"),
                                 hint="write:  return value   (success)   or   return error.Name   (failure)")
            return None
        if inner in ("error", ("opt", "error")):        # (T, error?) وT هنا خطأ: لا يُعرف النجاح من الفشل
            self.raise_error(f"the value of '{func['name']}' is an error here, so success and failure look the same", node.value_expr,
                             hint="put it in a struct, or give the error through a parameter:  out &error?")
        if isinstance(node.value_expr, TryNode):
            # return try f(): الخطأ يمرّ، والقيمة هي ناتج هذه الدالة
            vt = self.analyze(node.value_expr)
            if vt == "void" and inner != "void":
                self.raise_error(f"{self.describe_call(node.value_expr.call)} returns an error alone, and the function '{func['name']}' returns a value too",
                                 node.value_expr.call, hint="write  try f()  on a line of its own, and then  return value")
            if vt == "void" or UNKNOWN in (inner, vt):
                return None
            if inner == "void":
                self.raise_error(f"the function '{func['name']}' returns 'error?' alone, so there is no value to return", node.value_expr.call,
                                 hint="write  _ = try f()  to drop the value.")
            self.check_success(func, inner, vt, node.value_expr.call)
            return None
        self.old_return(func, inner, node)
        vt = self.analyze_expected(node.value_expr, inner if inner not in ("void", UNKNOWN) else None, allow=isinstance(node.value_expr, (FuncCallNode, CallExprNode)))
        if is_fallible(vt):
            self.fallible_misuse(node.value_expr, vt, "return ")
        if vt == UNKNOWN:
            return None
        if vt in ("error", ("opt", "error")):
            if vt != "error" and inner != "void":
                self.raise_error("this error may be nil, and then there is no value to return", node.value_expr,
                                 hint=f"check it first:  if {place_text(node.value_expr) or 'x'} != nil:  and return it inside.")
            node.sem_error_return = True
            source, restrict = self.returned_error_source(node.value_expr)
            self.contribute_error(source, restrict, node.value_expr)
            node.error_expr, node.value_expr = node.value_expr, None
            return None
        if inner == "void":
            self.raise_error(f"the function '{func['name']}' returns 'error?' alone, so there is no value to return", node.value_expr,
                             hint="drop the value after 'return', or change the return type ((i64, error?), say).")
        self.check_success(func, inner, vt, node.value_expr)
        return None

    def check_success(self, func, inner, vt, node):
        """قيمة النجاح من نوع القيمة المكتوب في التوقيع."""
        if UNKNOWN in (inner, vt):
            return
        message = (f"the returned value's type '{type_to_arabic(vt)}' does not match '{type_to_arabic(inner)}' in the return type of the function '{func['name']}'")
        if isinstance(inner, tuple) and not is_pointer(inner) and not is_optional(inner):
            if not spec_matches(inner, vt) and not lang_types.settles(inner, vt):
                self.raise_error(message, node)
        else:
            self.check_assignable(inner, vt, node, message)

    # ---------------------------------------------------------------- الأخطاء (docs/errors-design.md)
    def visit_ErrorSetNode(self, node):
        if self.current_func is not None:
            self.raise_error("'errors:' is only at the top level of the file", node, length=len("errors"))
        seen = set()
        for name, line, column in node.names:
            at = ErrorValueNode(name, line=line, column=column)
            if name in STANDARD_ERRORS:
                self.report(f"the error '{name}' is from the standard set: it is not defined again", at, length=len(name),
                            hint="use it directly: error." + name)
            elif name in seen:
                self.report(f"the error '{name}' is repeated in 'errors:'", at, length=len(name))
            seen.add(name)
        return None

    def visit_ErrorValueNode(self, node):
        if node.name not in lang_types.ERROR_NAMES:
            self.raise_error(
                f"the error '{node.name}' is not defined", node, length=len("error.") + len(node.name),
                hint=did_you_mean(node.name, lang_types.ERROR_NAMES,
                                  extra="define the program's errors in a block:  errors:  then one name per line"),
            )
        node.sem_error_code = lang_types.ERROR_NAMES.index(node.name) + 1
        if node.text is not None:
            t = self.analyze_value(node.text)
            if t not in ("str", UNKNOWN):
                self.raise_error(f"the text of an error is a 'str', and '{type_to_arabic(t)}' was found", node.text,
                                 hint=self.optional_hint(t) or "join what you want to say with +:  error.BadLine(\"line \" + str(n))")
        return "error"

    def check_container_return(self, func, spec, vt, node):
        """دالة معلنة بإرجاع حاوية/هيكل: نوعها الدقيق يُحدَّد من أول 'return' ويجب أن يتفق الباقي معه."""
        name = func["name"]
        if is_pointer(spec) and vt == "none":
            vt = spec                   # ارجع لاشيء من دالة ترجع مؤشراً
        if is_concrete(spec) and lang_types.settles(spec, vt):
            vt = spec                   # الديناميكي يُنقل إلى المستدعي، ويثبت إن كان النوع المكتوب ثابتاً
        if not self.matches_kind(spec, vt):
            self.raise_error(
                f"the returned value's type '{type_to_arabic(vt)}' does not match the declared return type '{type_to_arabic(spec)}' of the function '{name}'",
                node.value_expr, hint=self.struct_mismatch_hint(spec, vt),
            )
        known = func["node"].return_types.get(func["key"])
        if known is None:
            func["node"].return_types[func["key"]] = vt
        elif known != vt and is_concrete(spec):
            self.raise_error(
                f"the returned value's type '{type_to_arabic(vt)}' does not match the declared return type '{type_to_arabic(spec)}' of the function '{name}'",
                node.value_expr,
            )
        elif known != vt:
            self.raise_error(
                f"the function '{name}' returns '{type_to_arabic(known)}' in one place and '{type_to_arabic(vt)}' in another",
                node.value_expr,
                hint="the function must return the same type on every path; declaring the item type settles it, like: list[str].",
            )

    def apply_std_dispatch(self, node):
        """
        ملفات.اغلق(ك) و ملفات.اكتب(ك, قيم...) (0.14.0): دالة وحدة قياسية واحدة لعدة أنواع، بلا تحميل في اللغة.
        الاسم ونوع الوسيط الأول (أو الثاني لشريحة) يختاران تنفيذها في الوحدة؛ والقيم بعد الأول في «*join» تُدمج نصاً واحداً بـ دمج_نصوص.
        """
        from .modules import STD_DISPATCH, SEPARATOR
        member, internal = node.std_dispatch
        node.std_dispatch = None
        module = next(m for m, table in STD_DISPATCH.items() if member in table)
        rule = STD_DISPATCH[module][member]
        if rule == "*join":
            rest = node.args[1:]
            if len(rest) == 1 and isinstance(rest[0], StringNode):
                return
            if rest:
                # 0.20.0 (البند 8): concat صيغة المخصص، فدمج المجمّع نفسه يسمّي المخصص الافتراضي صراحةً
                spaced = [p for r in rest for p in (StringNode(" ", line=r.line, column=r.column), r)][1:]     # كـprint (0.22.1)
                pieces = spaced + [DefaultAllocatorNode(line=rest[0].line, column=rest[0].column)]
                joined = FuncCallNode("concat", pieces, line=rest[0].line, column=rest[0].column)
                node.args = node.args[:1] + [joined]
                node.arg_names = node.arg_names[:1] + [None]
            return
        if not node.args:
            return
        if "slice" in rule:
            second = self.analyze_value(node.args[1]) if len(node.args) > 1 and not isinstance(node.args[1], (ListNode, NumberNode)) else None
            if isinstance(second, tuple) and second[0] == "slice":
                node.name = internal(rule["slice"])
            return
        first = self.analyze_value(node.args[0])
        if isinstance(first, tuple) and first and first[0] == "struct":
            short = first[1].rsplit(SEPARATOR, 1)[-1]
            if short in rule:
                node.name = internal(rule[short])

    def visit_FuncCallNode(self, node):
        if getattr(node, "std_dispatch", None):
            self.apply_std_dispatch(node)
        name = node.name
        scope = self.current_scope
        internal = BUILTINS.get(name)
        if internal is not None and internal.internal and not internal.removed \
                and not (self.module is not None and self.module.is_std):
            # دالة داخلية للمكتبة القياسية: لبرنامج المستخدم اسم غير معرّف
            self.raise_error(f"the function '{name}' is not defined", node, length=len(name),
                             hint="names starting with an underscore are internal to the standard library; import the module and use its functions.")
        is_builtin = resolve_builtin(name, scope) is not None
        named = next((i for i, n in enumerate(node.arg_names) if n is not None), None)
        if named is not None and (is_builtin or not (scope.contains_struct(name)
                                                     or name in self.generic_struct_templates)):
            for a in node.args:
                self.analyze_value(a)
            self.raise_error(
                f"named values (name = value) are only for building structs, and '{name}' is not a struct",
                self.arg_name_node(node, named),
                hint="pass the arguments in order, or use '==' if you meant a comparison.",
                length=len(node.arg_names[named]),
            )
        if is_builtin and name in ("list_of", "copy") and len(node.args) == 2:
            self.mark_built_in_allocator(node.args[0])
        if is_builtin:
            if self.is_new_call(node):
                return self.analyze_new(node)
            return self.analyze_builtin(node)
        if name in lang_types.ENUMS and not scope.contains_struct(name) and scope.lookup(name) is None:
            # لون(ن): من رقم العضو إلى العضو، !لون (خارج الأعضاء خطأ.خارج_المدى)
            if len(node.args) != 1:
                self.raise_error(f"'{name}(...)' takes the member's number only", node, length=len(name))
            at = self.analyze_value(node.args[0])
            if at not in ("int", UNKNOWN):
                self.raise_error(f"'{name}(...)' takes a number (the member's number from 0), not '{type_to_arabic(at)}'", node.args[0])
            node.sem_enum_conversion = name
            return ("fallible", ("enum", name))
        if name in self.generic_struct_templates and scope.lookup(name) is None:
            # بناء هيكل معمَّم بالاستنتاج: زوج("عمر", 31) (0.16.0)
            return self.analyze_generic_struct_init(node, name, node.args)
        if scope.contains_struct(name):
            t = self.analyze_struct_init(node, name, node.args)
            return t
        if scope.contains_function(name):
            t = self.analyze_call(node)
            return t

        symbol = scope.lookup(name)
        if symbol is not None and symbol.type == UNKNOWN:
            # متغير رُفض نوعه أو قيمته: الخطأ الأول بُلّغ، فلا «متغير وليس دالة» أثراً له (6.4)
            for a in node.args:
                self.analyze_value(a.place_expr if isinstance(a, RefNode) else a)
            return UNKNOWN
        if symbol is not None and is_function_type(symbol.type):
            self.lookup_variable(name, node)
            return self.analyze_indirect_call(node, symbol.type)

        for a in node.args:
            self.analyze_value(a.place_expr if isinstance(a, RefNode) else a)      # الخطأ هنا أن الدالة غير معرَّفة، لا علامة & (0.25.0)

        if scope.lookup(name):
            self.raise_error(
                f"'{name}' is a variable, not a function", node,
                hint="brackets () are only used to call functions.", length=len(name),
            )
        if name in REMOVED_BUILTINS:                       # 0.20.0 (البند 8): تشخيص مهاجر لمدمجة محذوفة
            self.raise_error(
                f"the builtin '{name}' was removed in 0.20.0: one way for each thing", node,
                hint=REMOVED_BUILTINS[name], length=len(name),
            )
        hint = self.other_module_hint(name, callable_wanted=True) or did_you_mean(
            name, self.callable_names(),
            extra="define the function with 'func' before calling it (its definition must appear in the file before the first call).",
        )
        self.raise_error(f"the function or struct '{name}' is not defined", node, hint=hint, length=len(name))

    def warn_type_name(self, name, node, what):
        """
        متغير أو معامل باسم نوع أو دالة (0.14.0، design-types-survey 1.6؛ Q2 لـ0.16.0): أسماء الأنواع والدوال
        ليست محجوزة، لكن الاسم المشترك يلتبس على القارئ. يبقى مقبولاً (لا كسر)، ويحذَّر.
        """
        if name in ARABIC_TYPES or name in lang_types.TYPE_ALIASES:
            kind = "the builtin type"
            hint = f"the same name as a type and as a value confuses the reader; give it a name that says what is in it (like {name}_now)."
        elif self.current_scope.contains_struct(self.own_name(name)):
            kind = "the struct"
            hint = f"the same name as a type and as a value confuses the reader; give it a name that says what is in it (like {name}_now)."
        elif self.own_name(name) in lang_types.ENUMS:
            kind = "the enum"
            hint = f"the same name as a type and as a value confuses the reader; give it a name that says what is in it (like {name}_now)."
        elif self.current_scope.contains_function(self.own_name(name)):
            kind = "the function"
            hint = f"the variable shadows the function '{name}'; give it a name that says what is in it (like {name}_value)."
        else:
            return
        self.warn(f"{what} '{name}' named after {kind} '{name}'", node,
                  hint=hint, length=len(name))

    def warn_builtin_name(self, name, node, what):
        builtin = BUILTINS.get(name)
        if builtin is None:
            return
        if builtin.keyword:
            self.warn(
                f"the name '{name}' is reserved for a builtin", node,
                hint=f"the call {name}(...) will always use the builtin; pick another name.",
            )
        else:
            verb = "shadows" if what == "the function" else "shadows"
            # مدمجة أُضيفت بعد 0.7.0: برنامج كان صحيحاً مع --strict يبقى صحيحاً (التحذير استشاري)
            advisory = getattr(builtin, "shadow_advisory", False)
            hint = f"after this definition the builtin '{name}' will not be available."
            if advisory:
                hint += " (an advisory warning with --strict: the builtin is newer than your program, and it does not stop the run.)"
            if self.warn(f"{what} '{name}' {verb} the builtin with the same name", node, hint=hint) and advisory:
                self.warnings[-1].advisory = True

    def analyze_builtin(self, node, in_loop_header=False):
        """فحص موحّد لاستدعاء دالة مدمجة: عدد الوسائط ثم أنواعها (حسب الجدول)."""
        name = node.name
        builtin = BUILTINS[name]
        if lang_types.STD_TEMPLATES and node.args and name in SLOTS_WORDS + NOT_SLOTS_WORDS and isinstance(node.args[0], (VarNode, GetFieldNode, IndexNode)):
            held = self.analyze_value(node.args[0])
            if lang_types.is_slots(held) and not (name == "remove" and len(node.args) != 2):
                return self.slots_word(node, held)
        if name in IN_PLACE_BUILTINS and node.args and isinstance(node.args[0], RefNode):
            # 0.23.0: المدمجات التي تغيّر معاملها كلها بلا &: append(q, 1)، وswap(q, 0, 1). و& لدوال المبرمج
            self.raise_error(f"'{name}' takes what it changes with no '&'", node.args[0], length=1,
                             hint=f"write  {name}({place_text(node.args[0].place_expr) or 'q'}{', ...' if len(node.args) > 1 else ''})  . '&' is for your own functions, whose parameter is '&T'.")
        if builtin.joins_args:
            arg_types = [self.analyze_joined_arg(node, a, i) for i, a in enumerate(node.args, 1)]
        else:
            arg_types = []
            for i, a in enumerate(node.args):
                if i in builtin.type_args:
                    arg_types.append(("type", self.type_argument(a, node)))
                else:
                    if i in builtin_list_params(name):
                        self.allow_part(a)
                    arg_types.append(self.analyze_expected(a, builtin.expected_arg(i, arg_types)))
        # --no-unsafe يمنع «خطر» وحدها: جديد وحرر ومحتوى عمليات عادية بالمخصص (docs/manual-memory.md، القسم 3)
        if builtin.special in ("new", "deref", "free") and not self.in_std_module():
            if self.advise_manual:
                self.warn_advisory(
                    f"'{name}' is manual memory: a double free and use after free are only caught with --debug-mem", node,
                    hint="an advisory warning with --strict: it does not stop the run.", length=len(name),
                )

        count = len(node.args)
        if getattr(builtin, "requires_allocator", False) and not (arg_types and arg_types[-1] == "allocator"):
            # 0.20.0 (البند 8): concat و list_of صيغتا المخصص، و'+' و'[...]' صيغتا الافتراضي
            self.raise_error(
                f"'{name}' needs an allocator since 0.20.0: it is the allocator form of a form the language "
                f"already has", node,
                hint=("concat(a, b, m) builds a str from an allocator, and a + b from the default; "
                      "list_of(q, m) builds a list from an allocator, and [ ... ] from the default."),
                length=len(name),
            )
        if builtin.takes_allocator and arg_types and arg_types[-1] == "allocator":
            # مدمجة تبني نصاً: المخصص الأخير اختياري (القرار 1)، ويُعرف بنوعه
            node.sem_allocator_last = True
            arg_types = arg_types[:-1]
            count -= 1
        elif builtin.takes_allocator or (getattr(builtin, "type_args", ()) == (0,) and builtin.max_args == 3
                                         and name in ("alloc", "try_alloc", "alloc_raw") and count == 2) \
                or (builtin.special == "free" and count == 1):
            self.no_default_error(f"'{name}' with no allocator allocates from the default one (or frees to it)", node,
                                  hint=f"pass the allocator last: {name}(..., a).", length=len(name))
        lo, hi = builtin.min_args, builtin.max_args
        if count < lo or (hi is not None and count > hi):
            if hi is None:
                need = "needs at least " + noun_phrase(lo, "argument")
            elif lo == hi:
                need = ("needs no arguments" if lo == 0 else
                        "needs " + noun_phrase(lo, "argument"))
            elif lo == 0:
                need = "takes at most " + noun_phrase(hi, "argument")
            else:
                need = f"needs {lo} to {hi} arguments"
            got = ("none" if count == 0 else
                   noun_phrase(count, "argument"))
            self.raise_error(
                f"'{name}' {need}, got {got}", node,
                hint=f"the form is: {builtin.usage}", length=len(name),
            )

        if not getattr(builtin, "accepts_optional", False):
            for index, (arg_t, arg) in enumerate(zip(arg_types, node.args)):
                if is_optional(arg_t):
                    self.raise_error(
                        f"argument number {index + 1} to '{name}' is of type '{type_to_arabic(arg_t)}' and may be nil", arg,
                        hint=self.optional_hint(arg_t))
        # 0.20.0 (البند 5): مدمجة تعدّل وسيطها الأول — المعامل للقراءة لا يُعدَّل بها
        self.check_in_place_builtin(name, node, arg_types)
        if UNKNOWN not in arg_types:
            builtin.check(self, node, arg_types)
        if builtin.loop_only and not in_loop_header:
            self.raise_error(
                f"'{name}' is only used in the head of a 'loop'", node,
                hint=f"the form is: {builtin.usage}", length=len(name),
            )
        result = builtin.result_type(arg_types) if UNKNOWN not in arg_types else builtin.returns
        return result

    # ------------------------------------------- collections.Slots بكلمات القائمة (docs/design-name-in-place.md، القسم ب)

    def slots_word(self, node, held):
        """append(units, x) وremove(units, h) وcontains(units, h) وlen(units): الأولان دالتان في المكتبة، والباقيان يولَّدان في موضعهما."""
        name, item = node.name, lang_types.slots_item(held)
        shown = place_text(node.args[0]) or "units"
        if name in NOT_SLOTS_WORDS:
            self.raise_error(f"'{name}' does not work on a '{shown_type(held)}': its things keep the order they came in, and are known by their handles", node, length=len(name),
                             hint=f"to go over them in another order, put the handles in a dynlist and sort that:  loop h, item in {shown}:")
        if len(node.args) != (1 if name == "len" else 2):
            self.raise_error(f"'{name}' of a '{shown_type(held)}' takes {noun_phrase(1 if name == 'len' else 2, 'argument')}", node, length=len(name),
                             hint=f"{'h = ' if name == 'append' else ''}{name}({shown}{dict(append=', item', len='').get(name, ', h')})")
        node.sem_slots = name
        self.check_in_place_builtin(name, node, [held])
        if name == "len":
            return "int"
        arg = node.args[1]
        if name == "append":
            t = self.analyze_expected(arg, item)
            self.check_assignable(item, t, arg, f"the value's type '{shown_type(t)}' does not match '{shown_type(item)}', which is what '{shown}' holds", holder=("list",))
            if t == UNKNOWN:
                return UNKNOWN
            t = item
        else:
            t = self.analyze_value(arg)
            self.check_handle(t, item, arg, shown, name == "contains")
            if t == UNKNOWN:
                return UNKNOWN if name == "remove" else "bool"
            if name == "contains":
                return "bool"
        arg.sem_type, arg._pre_analyzed = t, t
        call = FuncCallNode(f"collections._{name}", [RefNode(node.args[0], line=node.line, column=node.column), arg], line=node.line, column=node.column)
        node.sem_call = call
        call.sem_type = self.analyze_call(call)
        arg.__dict__.pop("_pre_analyzed", None)
        return call.sem_type

    def check_handle(self, t, item, node, shown, or_nil=False):
        """هل هذا مقبض لما في الحاوية؟ or_nil: ويُقبل ما قد يكون nil (contains، و&units[h] ifnil)."""
        if t == UNKNOWN:
            return
        known = lang_types.handle_item(t[1] if is_optional(t) else t)
        if known == item and is_optional(t) and not or_nil:
            self.raise_error(f"this handle may be nil, and '{shown}' is asked for what it knows", node, hint=f"item = &{shown}[h] ifnil:   asks for both, or check it first:  if h != nil:")
        if known != item:
            what = "a number" if is_integer(t) else f"a '{shown_type(t)}'"
            self.raise_error(f"'{shown}' gives its things by their handles, and {what} was found", node, hint=f"h = append({shown}, item)   gives the handle, and  loop h, item in {shown}:   gives them all")

    def analyze_joined_arg(self, call, arg, position):
        """وسيط لدالة مدمجة تدمج وسائطها (اطبع، اقرأ): خطؤه يذكر رقم الوسيط."""
        t = self.analyze(arg)
        if is_fallible(t):
            self.fallible_misuse(arg, t)
        if t == "void":
            fname = arg.name if isinstance(arg, FuncCallNode) else None
            what = f"the function '{fname}' returns nothing" if fname else "this expression produces no value"
            self.raise_error(
                f"argument number {position} to '{call.name}' cannot be printed: {what}",
                arg,
                hint="call it on a line of its own before this line, or change its return type if you want to print its result.",
                length=len(fname) if fname else 1,
            )
        return t

    # ----------------------------------------- البند 5 (0.20.0): القراءة افتراضاً والتعديل بـ«&»

    def writable_symbol(self, name):
        """رمز الاسم إن كان معاملاً للقراءة فقط في الدالة الجارية، وإلا None."""
        if self.current_scope is None or not name:
            return None
        symbol = self.current_scope.lookup(name)
        if symbol is None or not getattr(symbol, "read_only", False):
            return None
        return symbol

    def param_type_source(self, symbol):
        return type_to_source(symbol.type) or type_to_arabic(symbol.type)

    def check_not_fixed(self, place, node, how, length=None, column=None):
        """
        نموذج الذاكرة 3: قائمة list[T] وقاموس map[K, V] لا يتغيران بعد بنائهما، ولا ما فيهما. الطريق كله يُفحص: q[0].name = x تغيّر ما
        في q إن كانت ثابتة. وترجع بعد أول حاوية ديناميكية؟ لا: ثابتة فوقها تملكها، فلا يوجد مثلها (الديناميكي داخل ثابت لا يُعدَّل).
        """
        at = place
        while isinstance(at, (IndexNode, GetFieldNode)):
            held = at.var_name if isinstance(at, IndexNode) else at.obj_expr
            if isinstance(held, str):
                symbol = self.current_scope.lookup(held)
                t = symbol.type if symbol is not None else None
            else:
                t = getattr(held, "sem_type", None)
            if lang_types.is_tuple(t):
                self.raise_error(f"'{place_text(held)}' is a tuple, and a tuple never changes", node, length=length, column=column,
                                 hint="make a new one:  t = (a, b)")
            if isinstance(at, IndexNode) and isinstance(t, tuple) and t and t[0] in ("list", "dict") and not lang_types.is_dynamic(t):
                shown = place_text(held)
                what, maker = ("list", "dynlist") if t[0] == "list" else ("map", "dynmap")
                self.raise_error(f"'{shown}' is a {what}, and a {what} never changes: {how}", node, length=length, column=column,
                                 hint=f"make it with {maker}(...), or take one from it:  d = copy({shown})")
            if held is None or isinstance(held, str):
                return
            at = held

    def check_place_writable(self, place, node, how, length=None, column=None, through=False):
        """
        0.20.0 (البند 5، قرار المالك): المعامل للقراءة، فالكتابة فيه خطأ ترجمة يقول الطريقين:
        «&» في التوقيع إن كان التغيير للمستدعي، أو نسخة محلية إن كان متغير عمل.

        والقاعدة على **خانة المعامل نفسها**: الكتابة عبر مؤشر (ذ.حقل و ذ[ف] حيث ذ مؤشر أو شريحة)
        تكتب في الكومة لا في المعامل، فتبقى جائزة كما كانت (الذاكرة اليدوية، البند 7).
        """
        name = place_base_name(place)
        symbol = self.writable_symbol(name)
        if symbol is None:
            return
        if through and isinstance(symbol.type, tuple) and symbol.type[0] in ("ptr", "slice"):
            return      # الكتابة عبر مؤشر أو شريحة: في الكومة لا في المعامل (الطبقة اليدوية)
        if getattr(symbol, "of_map", None) is not None:
            shown = symbol.of_map
            self.raise_error(f"'{name}' is the value in the map, for reading, and {how}", node, length=length if length is not None else len(name), column=column,
                             hint="pick another name for the loop variable." if "loop variable" in how else
                             f"to change the map go over a copy of its keys:  loop k in keys({shown}):  and then write  {shown}[k] = ...  . or take a copy:  m = copy({name})")
        if symbol.place is not None:
            self.mark_read(name)
            self.raise_error(f"'{name}' names a place in '{symbol.place}', which is only read here, and {how}", node,
                             length=length if length is not None else len(name), column=column,
                             hint=f"take a copy to change:  m = copy({name})")
        written = self.param_type_source(symbol)
        # النسخة المحلية: الحاوية تُنسخ بـcopy (إسنادها يشارك عناصرها)، وغيرها بالإسناد
        shares = isinstance(symbol.type, tuple) and symbol.type[0] in ("list", "dict", "array")
        local = f"m = copy({name})" if shares else f"m = {name}"
        self.raise_error(
            f"the parameter '{name}' is read-only and {how}", node,
            hint=f"if the change is meant for the caller write it a reference: {name} &{written} in the signature "
                 f"and &value at the call site. And if it is a working variable take a local copy: {local}.",
            length=length if length is not None else len(name), column=column,
        )

    def check_in_place_builtin(self, name, node, arg_types=None):
        """مدمجة تعدّل وسيطها الأول في مكانه: وسيطها معامل للقراءة؟ خطأ البند 5."""
        if name not in IN_PLACE_BUILTINS or not node.args:
            return
        if name != "free":
            first = node.args[0]
            t = getattr(first, "sem_type", None)
            if isinstance(t, tuple) and t and t[0] in ("list", "dict") and not lang_types.is_dynamic(t):
                what, maker = ("list", "dynlist") if t[0] == "list" else ("map", "dynmap")
                self.raise_error(f"'{place_text(first)}' is a {what}, and a {what} never changes: '{name}' needs a {maker}", first,
                                 hint=f"make it with {maker}(...), or take one from it:  d = copy({place_text(first)})")
            self.check_not_fixed(first, first, f"'{name}' changes what is in it")
        base = place_base_name(node.args[0])
        symbol = self.writable_symbol(base)
        if symbol is None:
            return
        if isinstance(symbol.type, tuple) and symbol.type[0] in ("ptr", "slice"):
            return      # free(z) على مؤشر: تحرير خانة الكومة، والمعامل نفسه لا يتغير
        self.check_place_writable(node.args[0], node.args[0], f"'{name}' changes it",
                                  through=not isinstance(node.args[0], VarNode))

    def analyze_ref_arg(self, arg, pname, fname, written):
        """«&مكان» وسيطاً لمعامل مرجع: المكان متغير يقبل التغيير، ونوعه نوع المعامل نفسه."""
        place = arg.place_expr
        if self.is_deref_call(place):
            # &deref(p): استعارة خانة الكومة التي يشير إليها المؤشر (الهيكل المحجوز بـnew)
            t = self.analyze_value(place)
            arg.sem_type = t
            return t
        base = place_base_name(place)
        # 0.21.0: وعنصر قائمة أو قاموس أو مصفوفة كذلك (&q[0]، &index[key]). الحاوية لا تتغير أثناء النداء: ما يُعار لا يُذكر
        # في الجملة نفسها مرة أخرى (E0598)، فموضع العنصر ثابت حتى ترجع الدالة
        item = isinstance(place, IndexNode)
        if item:
            container = getattr(place, "var_name", None)
            held = self.analyze_value(VarNode(container, line=place.line, column=place.column - len(container))
                                      if isinstance(container, str) else container)
            item = isinstance(held, tuple) and held[0] in ("list", "dict", "array") or is_raw_place(held) or lang_types.is_slots(held)
        if base is None or not (isinstance(place, (VarNode, GetFieldNode)) or item):
            self.raise_error(
                "'&' is written before a variable, or before a field or an item of one", arg,
                hint=f"the parameter '{pname}' of '{fname}' is written '&{written}', so the argument is a place "
                     f"the function changes: &value, &value.field, &list[0], &map[key], or &deref(p) for a slot from 'new'.",
            )
        symbol = self.current_scope.lookup(base) if self.current_scope is not None else None
        if symbol is not None and symbol.is_const:
            self.raise_error(
                f"the constant '{base}' is not lent for changing with '&'", arg,
                hint="constants do not change after they are defined; use an ordinary variable.",
                length=len(base),
            )
        if symbol is not None and symbol.place is not None and symbol.read_only:
            self.check_place_writable(place, arg, "'&' lends it to a function that changes it")
        if symbol is not None and getattr(symbol, "read_only", False):
            self.raise_error(
                f"the parameter '{base}' is read-only and is not lent for changing with '&'", arg,
                hint=f"write it a reference in this function too: {base} &{self.param_type_source(symbol)}, "
                     f"and &value at its call site.",
                length=len(base),
            )
        t = self.analyze_value(place)
        name, fields = self.field_path(place)
        self.place_written(place)
        if name is not None:
            declared = self.place_key(place)[1]
            if getattr(place, "sem_unwrap", False) and self.wants_optional(written):
                place.sem_unwrap, place.sem_type = False, declared      # تُعار الخانة كلها: الدالة قد تضع nil
                t = declared
            keep = getattr(place, "sem_unwrap", False)
            facts = {k: v for k, v in self.narrowing[-1].items() if keep and k == self.place_key(place)[0]}
            self.forget_place(name, fields)
            self.narrowing[-1].update(facts)
        arg.sem_type = t
        return t

    @staticmethod
    def wants_optional(written):
        return bool(getattr(written, "optional", False)) or str(written).endswith("?")

    def check_ref_arguments(self, node, fnode, params, fname):
        """
        قبل تحليل الوسائط: «&» عند النداء تطابق «&» في التوقيع. المعامل المرجع يُكتب وسيطه «&اسم»
        فيرى القارئ عند النداء أن الدالة تغيّره، والمعامل العادي لا يقبل «&».
        """
        refs = getattr(fnode, "ref_params", frozenset())
        for arg, (pname, ptype) in zip(node.args, params):
            is_ref = pname in refs
            if isinstance(arg, RefNode):
                if not is_ref:
                    self.analyze_value(arg.place_expr)      # الاسم قُرئ: لا يُقال بعد هذا الخطأ إنه لا يُقرأ
                if getattr(ptype, "take", False):
                    self.raise_error(
                        f"the parameter '{pname}' of '{fname}' takes the value over, so the argument is not written '&'", arg,
                        hint="remove the '&'. the name is empty after the call; to keep the value give a copy:  copy(...)")
                if not is_ref:
                    self.raise_error(
                        f"the parameter '{pname}' of '{fname}' is read-only, so the argument is not written '&'", arg,
                        hint=f"remove the '&', or write the parameter a reference: {pname} &{ptype} in the signature.",
                    )
                arg.__dict__["_pre_analyzed"] = self.analyze_ref_arg(arg, pname, fname, ptype)
            elif is_ref:
                place = ""
                if isinstance(arg, (VarNode, GetFieldNode, IndexNode)):
                    base = place_base_name(arg)
                    place = f"&{base}" if base else "&value"
                else:
                    place = "&value"
                self.raise_error(
                    f"the parameter '{pname}' of '{fname}' is written '&{ptype}': the argument is written '&'", arg,
                    hint=f"write {place}: '&' at the call site says that the function changes this value. "
                         f"And if you did not mean a change, pass a copy: m = value, then {fname}(..., &m).",
                )

    # ----------------------------------------- اسم لشيء في مكانه: unit = &units[i]  (docs/design-name-in-place.md)

    def visit_BindNode(self, node):
        """
        unit = &units[i]: الاسم عنوان الأصل، يُقرأ ويُكتب كمعامل &. ومن أصل للقراءة (معامل بلا &، أو list ثابتة) اسم للقراءة. وما يبقيه صالحاً
        في lifetime.py. ومع ifnil: كتلة تغادر حين لا شيء هناك: مفتاح ليس في القاموس، أو مقبض لشيء ذهب، أو اختياري هو nil.
        """
        name, ref = node.var_name, node.value_expr
        place = ref.place_expr
        self.warn_deferred(node)
        if node.expected_type is not None:
            self.raise_error(f"'{name}' names a place, and the place has its type already", node, length=len(name), hint=f"write:  {name} = &...")
        base = place_base_name(place)
        if base is None or not isinstance(place, (VarNode, GetFieldNode, IndexNode)):
            self.raise_error("'&' names a place that stays: a variable, a field, or an item", ref, length=1,
                             hint=f"{name} = &list[i], &map[key], or &value.field. for a value that a call makes write  {name} = ...  with no '&'.")
        existing = self.assignment_symbol(name, node)
        if existing is not None and existing.place is None and not getattr(existing, "of_loop", False):
            self.raise_error(f"'{name}' is a variable with a value of its own, and it cannot name a place too", node, length=len(name),
                             hint="take a new name for the place.")
        self.asked_place = place if node.body is not None else None     # &units[h] ifnil: وh نفسه قد يكون nil
        try:
            t = self.analyze_value(place)
        finally:
            self.asked_place = None
        origin = self.current_scope.lookup(base)
        if origin is not None and origin.is_const:
            self.raise_error(f"'{base}' is a constant, and no name is given to a place in it", ref, length=1, hint=f"take a copy:  {name} = copy(...)")
        if t != UNKNOWN and self.sized_place(place):
            self.raise_error(f"'{name}' cannot name a number of a fixed size in its place", ref, length=1,
                             hint=f"read it into a variable, and write it back:  {name} = ...")
        fixed = False
        try:
            self.check_not_fixed(place, place, "")
        except CompilerError:
            fixed = True
        node.sem_ifnil = None
        if node.body is not None:
            held = place.var_name if isinstance(place, IndexNode) else None
            held_t = getattr(held, "sem_type", None) if not isinstance(held, str) else getattr(self.current_scope.lookup(held), "type", None)
            t = self.as_declared(place, t)
            if t == UNKNOWN:
                node.sem_ifnil = "item"
            elif isinstance(held_t, tuple) and held_t[0] == "dict" or lang_types.is_slots(held_t):
                node.sem_ifnil = "item"
            elif is_optional(t):
                node.sem_ifnil, t = "optional", t[1]
            else:
                self.raise_error(f"'{name}' always has a place here, so it takes no 'ifnil'", ref, length=1,
                                 hint="'ifnil' is for a key of a map, a handle, or a place that may be nil. remove the block.")
            self.ifnil_body(name, node)
        if existing is not None and UNKNOWN not in (existing.type, t) and existing.type != t:
            self.raise_error(f"'{name}' names a '{type_to_arabic(existing.type)}', and this place holds a '{type_to_arabic(t)}'", node, length=len(name),
                             hint="take another name for it.")
        self.forget_place(name)
        symbol = existing
        if symbol is None:
            self.warn_type_name(name, node, "the variable")
            symbol = Symbol(name, t, by_ref=True)
            symbol.def_line, symbol.def_node = node.line, node
            self.current_scope.define(name, symbol)
            self.declare_read_check(name, node)
        symbol.place = place_text(place) or base
        symbol.read_only = symbol.read_only or fixed or bool(origin is not None and origin.read_only)
        ref.sem_type = t
        places = self.__dict__.setdefault("places", {})
        entry = (self.symbol_key(base), tuple(all_fields(place)))
        if entry not in places.setdefault(self.symbol_key(name), []):
            places[self.symbol_key(name)].append(entry)
        return None

    def sized_place(self, place):
        """هل يُخزَّن هناك عدد بحجم ثابت (u8 في array[u8, n])؟ يُقرأ i64، فلا عنوان له من نوعه."""
        if isinstance(place, IndexNode):
            held = place.var_name
            t = getattr(held, "sem_type", None) if not isinstance(held, str) else self.current_scope.lookup(held).type
            return isinstance(t, tuple) and t[0] in ("list", "array") and value_type(t[1]) != t[1]
        if isinstance(place, GetFieldNode):
            t = self._struct_field(place, place.obj_expr.sem_type)
            return value_type(t) != t
        return False

    def ifnil_body(self, name, node):
        """كتلة ifnil: تغادر على كل طريق، ولا يُقرأ الاسم فيها."""
        before = set(self.assigned)
        siblings = self.Siblings(self, True)
        siblings.begin()
        self.assigned = before - {name}
        self.no_place = getattr(self, "no_place", ()) + (name,)
        self.push_narrowing({})
        try:
            self.analyze_block(node.body)
        finally:
            self.pop_narrowing()
            self.no_place = self.no_place[:-1]
        siblings.end(False)
        siblings.done()
        self.assigned = before
        if not self.terminates(node.body):
            self.report(f"the 'ifnil' block goes on to the lines below, where '{name}' has nothing", node, length=len(name),
                        hint="end it with return, skip or stop.")

    def as_declared(self, node, t):
        """ifnil بعد أن عُرف أنه ليس nil: زائدة لا خطأ، كـ x != nil بعد فحصه. يرجع نوعه المكتوب."""
        if not getattr(node, "sem_unwrap", False):
            return t
        node.sem_unwrap = False
        node.sem_type = node.sem_declared if isinstance(node, GetFieldNode) else self.current_scope.lookup(node.name).type
        return node.sem_type

    def visit_IfNilNode(self, node):
        """x = f() ifnil: كتلة تغادر. وبعدها x هي القيمة نفسها لا الاختياري."""
        name = node.var_name
        t = self.as_declared(node.value_expr, self.analyze_value(node.value_expr))
        if t != UNKNOWN and not is_optional(t):
            self.raise_error(f"this value is never nil, so it takes no 'ifnil': it is '{type_to_arabic(t)}'", node, length=len(name), hint="remove the block.")
        self.ifnil_body(name, node)
        ready = ReadyNode(origin=OriginLink(node.value_expr), line=node.line, column=node.column)
        ready.sem_type = t[1] if t != UNKNOWN else t
        node.sem_assign = AssignNode(name, ready, line=node.line, column=node.column)
        self.analyze_statement(node.sem_assign)
        return None

    def visit_RefNode(self, node):
        """«&» في غير موضع الوسيط: خطأ يقول أين تُكتب (البند 5)."""
        self.analyze_value(node.place_expr)         # الاسم قُرئ: لا يُقال بعد هذا الخطأ إنه لا يُقرأ
        self.raise_error(
            "'&' is only written for an argument to a parameter declared '&T'", node,
            hint="'&' lends a variable to a function that changes it: func move(p &point) and move(&pt). and on a line of its own it gives a name to a place:  unit = &units[i]  . "
                 "It is not a value, so it is not kept in a field or a list, and not returned.",
        )

    def analyze_call(self, node):
        name = node.name
        info = self.current_scope.get_function(name)
        if info.get("extern"):
            return self.analyze_extern_call(node, info)
        fnode = info["node"]
        params = fnode.params
        if (len(node.args) == len(params) - 1 and info["param_specs"] and info["param_specs"][-1] == "allocator"):
            # معامل المخصص الأخير متروك: يُمرَّر الافتراضي (القرار 1 في docs/manual-memory.md)
            self.no_default_error(f"the last allocator argument to '{name}' is left out", node,
                                  hint=f"pass the allocator last: {name}(..., a).", length=len(name))
            node.args.append(DefaultAllocatorNode(line=node.line, column=node.column))
            node.arg_names.append(None)
            if getattr(node, "arg_name_positions", None) is not None:
                node.arg_name_positions.append(None)
        if fnode.unsafe:
            self.require_unsafe(f"calling the danger function '{name}'", node, length=len(name))

        # 0.20.0 (البند 5): «&» عند النداء تطابق «&» في التوقيع، ووسيط المرجع يُحلَّل مكاناً
        self.check_ref_arguments(node, fnode, params, name)
        specs = list(info["param_specs"]) + [None] * len(node.args)
        for a, spec, taken in zip(node.args, specs, [getattr(t, "take", False) for _n, t in params] + [False] * len(node.args)):
            if (self.takes_part(spec) or spec == "list") and not taken:
                self.allow_part(a)
        arg_types = [self.analyze_expected(a, spec) for a, spec in zip(node.args, specs)]

        if len(node.args) != len(params):
            sig = ", ".join(f"{p} {t}" for p, t in params)
            need = ("needs no arguments" if not params else
                    "needs " + noun_phrase(len(params), "argument"))
            got = ("none" if not node.args else
                   noun_phrase(len(node.args), "argument"))
            returns = "" if str(fnode.return_type) == "void" else f" {fnode.return_type}"     # 0.20.1: void لا تُكتب
            self.raise_error(
                f"the function '{name}' {need}, got {got}", node,
                hint=f"the definition: func {NAME_DISPLAY.get(name, name)}({sig}){returns}", length=len(name),
            )

        resolved = []
        ref_names = getattr(fnode, "ref_params", frozenset())
        for (pname, ptype), spec, at, arg in zip(params, info["param_specs"], arg_types, node.args):
            if at == UNKNOWN or spec == UNKNOWN:
                resolved.append(at if spec == UNKNOWN else spec)
                continue
            if pname in ref_names and at != spec and not isinstance(spec, tuple) \
                    and spec not in (fnode.type_params or ()):
                # المرجع هو خانة المستدعي نفسها، فلا تحويل ولا توسيع عندها (العدديّ والنصّي؛
                # والمركَّب والمعمَّم يفحصهما matches_kind كغيرهما)
                self.raise_error(
                    f"the reference argument for the parameter '{pname}' in the function '{name}' must be of type "
                    f"'{type_to_arabic(spec)}' exactly but '{type_to_arabic(at)}' was passed", arg,
                    hint=f"a '&' parameter is the caller's own variable, so its type matches with no conversion: "
                         f"put the value in a variable of type '{type_to_arabic(spec)}' and pass it.",
                )
            if isinstance(spec, tuple) and not is_optional(spec):
                exact = pname not in ref_names or lang_types.is_dynamic(spec) == lang_types.is_dynamic(at)
                if not self.matches_kind(spec, at) or not exact:
                    self.raise_error(
                        f"the argument for the parameter '{pname}' in the function '{name}' must be of type '{type_to_arabic(spec)}' but '{type_to_arabic(at)}' was passed",
                        arg, hint=self.struct_mismatch_hint(spec, at) or self.pointer_mismatch_hint(spec, at),
                    )
                # المعمَّم: المواصفة فيها معامل نوع أو نسخة لم تكتمل، فنوع هذه النسخة هو الفعلي
                keep_spec = is_concrete(spec)
                resolved.append(spec if keep_spec else at)
            else:
                if not is_assignable(spec, at) or not (ptype.take or lang_types.lendable(spec, at)):
                    hint = "there is no automatic conversion from a fraction to an integer." if (spec == "int" and at == "float") else None
                    self.raise_error(
                        f"the argument for the parameter '{pname}' in the function '{name}' must be of type '{type_to_arabic(spec)}' but '{type_to_arabic(at)}' was passed",
                        arg, hint=hint,
                    )
                resolved.append(spec)

        ret_spec = info["ret_type"]
        if UNKNOWN in resolved or ret_spec == UNKNOWN:
            return UNKNOWN if isinstance(ret_spec, tuple) and not is_optional(ret_spec) else ret_spec

        key = tuple(resolved)
        # الشجرة المنوَّعة: نسخة الدالة التي يستدعيها هذا الموضع (أنواع معاملاتها بعد التحويل)
        node.sem_instance = key
        self.instantiate(info, key, node)
        # الدالة المعمَّمة: نوع الإرجاع المكتوب بمعاملات النوع (ن، ن؟، !ن، قائمة[ن]) يصير نوع هذه النسخة
        ret_spec = self.instance_return_type(info, resolved, node)
        if not isinstance(ret_spec, tuple) or is_optional(ret_spec):
            return ret_spec

        concrete = fnode.return_types.get(key)
        if concrete is None:
            if info["instances"][key] == "analyzing":
                self.raise_error(
                    f"could not settle what the function '{name}' returns at this recursive call", node,
                    hint="put the stopping case (a return with a direct value) before the recursive call inside the function.",
                    length=len(name),
                )
            return UNKNOWN
        return concrete

    def instance_return_type(self, info, param_types, node):
        """
        نوع إرجاع نسخة دالة معمَّمة: معاملات النوع في النوع المعلن تُستبدل بأنواع وسائط هذه النسخة
        (design-generics 8). يرجع النوع المعلن كما هو لدالة بلا معاملات نوع.
        """
        declared = info["ret_type"]
        if not getattr(info["node"], "type_params", None):
            return declared
        bindings = {}
        for spec, actual in zip(info["param_specs"], param_types):
            unify_type_params(spec, actual, bindings)
        if not bindings:
            return declared
        return self.finalize_generic(substitute_type_params(declared, bindings), node)

    def instantiate(self, info, key, node):
        """يحلّل نسخة الدالة لهذه الأنواع إن لم تُحلَّل بعد (لاستدعاء، أو لأخذ الدالة قيمة)."""
        fnode, name = info["node"], info["node"].name
        # فحص «لا تُرجع قيمة» بنوع إرجاع هذه النسخة: المعمَّمة المعلنة 'ن' نوعها هنا ملموس
        ret_spec = self.instance_return_type(info, list(key), node)
        if key in info["instances"]:
            return
        info["instances"][key] = "analyzing"
        errors_before = len(self.errors)
        self.analyze_function_body(info, list(key))
        self.blame_call_site(info, node, errors_before)
        info["instances"][key] = "done"
        if (isinstance(ret_spec, tuple) and not is_optional(ret_spec) and key not in fnode.return_types
                and len(self.errors) == errors_before):
            self.report(
                f"the function '{name}' is declared with the return type '{type_to_arabic(ret_spec)}' but it returns no value",
                fnode, hint="add 'return value' inside the function.", length=len(name),
            )

    def own_name(self, name):
        """الاسم الداخلي لاسم كُتب بلا وحدته في الملف الجاري: كل اسم في وحدة يُحلّ فيها (0.22.1)، ولا يصله اسم في main."""
        return name if self.module is None or "." in name else self.module.internal(name)

    def function_value(self, node):
        """اسم دالة بلا أقواس: مؤشر دالة بنوع توقيعها المعلن (docs/low-level.md)."""
        name = node.name
        info = self.current_scope.get_function(name)
        if info.get("extern"):
            self.raise_error(
                f"the extern function '{name}' cannot be taken as a value", node, length=len(name),
                hint=f"define a Meem function that calls it and take that one as a value:  func wrapper(...) ...:  return {name}(...)",
            )
        fnode = info["node"]
        if fnode.unsafe:
            self.require_unsafe(f"taking the danger function '{name}' as a value", node, length=len(name))
        marked = next(((n, t) for n, t in fnode.params if t.by_ref or t.take), None)
        if marked is not None:
            # نوع الدالة func(T) لا يقول & ولا take، ومن يناديها عبره يعطيها قيمة للقراءة (0.25.0)
            self.raise_error(
                f"the function '{name}' cannot be taken as a value: its parameter '{marked[0]}' is written '{'&' if marked[1].by_ref else 'take '}{marked[1]}'", node,
                hint="a function type has parameters for reading only. call the function itself, or take one that reads its parameters.", length=len(name))
        specs, ret = tuple(info["param_specs"]), info["ret_type"]
        # دالة ترجع !ن تُؤخذ قيمة منذ 0.14.0 (design-0.11 القسم 2.5)، ونوعها داله(...) !ن: المطابقة في الفشل تامة
        if UNKNOWN in specs or ret == UNKNOWN:
            return UNKNOWN
        if not all(is_concrete(t) for t in specs) or not is_concrete(ret):
            self.raise_error(
                f"the function '{name}' cannot be taken as a value: its parameter or return types are not fully specified", node,
                hint="a function pointer is one instance with fixed types: write the types in full (list[i64], not list).",
                length=len(name),
            )
        self.instantiate(info, specs, node)
        node.sem_function = (name, specs)
        return ("func", specs, ret)

    def analyze_indirect_call(self, node, ftype, name=None):
        """استدعاء عبر متغير من نوع داله(...)، أو عبر تعبير (CallExprNode، name نصّه للرسائل)."""
        name = name or node.name
        params, ret = ftype[1], ftype[2]
        for a, p in zip(node.args, params):
            if self.takes_part(p):
                self.allow_part(a)
        arg_types = [self.analyze_expected(a, p) for a, p in zip(node.args, list(params) + [None] * len(node.args))]
        if len(node.args) != len(params):
            need = ("needs no arguments" if not params else
                    "needs " + noun_phrase(len(params), "argument"))
            got = ("none" if not node.args else
                   noun_phrase(len(node.args), "argument"))
            self.raise_error(f"'{name}' of type '{type_to_arabic(ftype)}' {need}, got {got}", node,
                             length=len(name))
        for position, (p, at, arg) in enumerate(zip(params, arg_types, node.args), 1):
            if at != UNKNOWN and not (is_assignable(p, at) and lang_types.lendable(p, at)) and not spec_matches(p, at):
                self.raise_error(
                    f"argument number {position} to '{name}' must be of type '{type_to_arabic(p)}' but '{type_to_arabic(at)}' was passed", arg)
        node.sem_indirect = ftype
        return ret

    def has_function_field(self, obj_type, field):
        """هل للقيمة (هيكل، أو مؤشر إلى هيكل) حقل بهذا الاسم من نوع داله(...)؟ (استدعاء الحقل يغلب الموحَّد)"""
        if is_pointer(obj_type) and isinstance(obj_type[1], tuple) and obj_type[1][0] == "struct":
            obj_type = obj_type[1]
        if not (isinstance(obj_type, tuple) and obj_type[0] == "struct"):
            return False
        names, types = self.struct_layout(obj_type)
        return field in names and is_function_type(types[names.index(field)])

    def try_uniform_call(self, node):
        """
        الاستدعاء الموحَّد (0.12.0، design-numerics القسم 8.1): س.ف(...) = ف(س, ...) إن لم يكن ف حقلاً من نوع داله.
        يحوّل العقدة في مكانها إلى FuncCallNode ويرجع نوعها، أو None ليبقى الاستدعاء استدعاء قيمة.
        """
        callee = node.callee
        if not isinstance(callee, GetFieldNode):
            return None
        obj, name = callee.obj_expr, callee.field_name
        if isinstance(obj, VarNode):
            info = self.current_scope.lookup(obj.name)
            if info is None:
                return None                     # اسم ليس متغيراً ولا وحدة: الرسالة القائمة
            obj_type = info.type
        else:
            obj_type = self.analyze_value(obj)
            obj._pre_analyzed = obj_type        # يُحلَّل مرة واحدة (analyze)
        if obj_type == UNKNOWN or self.has_function_field(obj_type, name):
            obj.__dict__.pop("_pre_analyzed", None)
            return None
        candidates = getattr(node, "ufcs_candidates", None)
        if candidates is None:                  # برنامج من ملف واحد: لا محمِّل وحدات
            known = self.current_scope.contains_function(name) or resolve_builtin(name, self.current_scope)
            candidates = [(name, name)] if known else []
        if len(candidates) > 1:
            fitting = []
            for written, internal in candidates:
                params = self.current_scope.get_function(internal).get("param_specs") or []
                if params and (is_assignable(params[0], obj_type) or spec_matches(params[0], obj_type)):
                    fitting.append(written)
            if len(fitting) > 1:
                self.raise_error(f"'{name}' is ambiguous in a dot call: {' and'.join(fitting)}", callee,
                                 hint=f"write the call in full: {fitting[0]}(...)", length=len(name),
                                 column=callee.column + 1)
            candidates = [c for c in candidates if c[0] in fitting] or candidates[:1]
        if not candidates:
            obj.__dict__.pop("_pre_analyzed", None)
            if isinstance(obj_type, tuple) and obj_type[0] in ("struct", "ptr"):
                return None                     # رسالة الحقل القائمة («لا يملك حقلاً باسم ...»)
            self.raise_error(f"no function '{name}' is called with a dot on a value of type '{type_to_arabic(obj_type)}'",
                             callee, hint="a dot call x.f(...) is f(x, ...): define the function or import it.",
                             length=len(name), column=callee.column + 1)
        written, internal = candidates[0]
        args = [obj] + list(node.args)
        node.__class__ = FuncCallNode
        for key in ("callee", "ufcs_candidates", "not_module_hint"):
            node.__dict__.pop(key, None)
        node.__init__(internal, args, line=callee.line, column=callee.column + 1)
        node.uniform_call = written
        return self.analyze(node)

    def visit_CallExprNode(self, node):
        """ق[0](س)، ع.ف(س)، صانع()(س): التعبير قبل القوسين قيمة من نوع داله(...)."""
        # المعمَّم (0.16.0) قبل الاستدعاء الموحَّد: اسم النوع ليس متغيراً، فتحليل الأقواس المربعة فهرسةً يخطئ.
        # معاملات نوع صريحة (س1): زوج[نص, عدد64](...) و صندوق[عدد64](...). والواحدة IndexNode تُحسم
        # بالاسم: اسم نوع معمَّم ← معاملات نوع، وإلا فهرسة (design-generics 2.3)
        if not isinstance(node, FuncCallNode):
            explicit = self.explicit_generic_call(node.callee)
            if explicit is not None:
                gname, texprs = explicit
                type_args = self.generic_explicit_args(texprs, node.callee)
                if getattr(node, "arg_names", None) is None:
                    node.arg_names = [None] * len(node.args)
                return self.analyze_generic_struct_init(node, gname, node.args, explicit=type_args)
            # بناء عضو في تعداد معمَّم: نتيجة.تم(5) بالاستنتاج، و نتيجة[عدد64].تم(5) صريحاً
            generic_enum = self.generic_enum_ctor(node.callee)
            if generic_enum is not None:
                return self.analyze_generic_enum_ctor(node, node.callee, *generic_enum)
        uniform = self.try_uniform_call(node)
        if uniform is not None or isinstance(node, FuncCallNode):
            return uniform
        callee = node.callee
        # بناء تعداد موسوم: شكل.دائرة(1.0) → CallExprNode(GetFieldNode(VarNode("شكل"), "دائرة"), [FloatNode(1.0)])
        if (isinstance(callee, GetFieldNode) and isinstance(callee.obj_expr, VarNode)
                and callee.obj_expr.name in lang_types.ENUMS
                and self.current_scope.lookup(callee.obj_expr.name) is None):
            enum_nm = callee.obj_expr.name
            member_nm = callee.field_name
            if lang_types.is_tagged_union(enum_nm):
                members = lang_types.ENUMS[enum_nm]
                if member_nm not in members:
                    self.raise_error(
                        f"the enum '{enum_nm}' has no member named '{member_nm}'", callee,
                        hint=did_you_mean(member_nm, members), length=len(member_nm))
                idx = members.index(member_nm)
                payload = lang_types.member_payload(enum_nm, idx)
                if not payload:
                    self.raise_error(
                        f"the member '{member_nm}' in the enum '{enum_nm}' has no payload: use it without brackets",
                        callee, length=len(member_nm))
                if len(node.args) != len(payload):
                    need = noun_phrase(len(payload), "argument")
                    got = noun_phrase(len(node.args), "argument")
                    self.raise_error(
                        f"the member '{member_nm}' in '{enum_nm}' needs {need}, got {got}", node,
                        length=len(member_nm))
                for arg, (field_name, field_type) in zip(node.args, payload):
                    self.analyze_expected(arg, field_type)
                node.sem_tagged_union_ctor = (enum_nm, idx)
                return ("enum", enum_nm)
        if isinstance(callee, GetFieldNode) and isinstance(callee.obj_expr, VarNode) \
                and self.current_scope.lookup(callee.obj_expr.name) is None:
            # اسم.دالة(...) واسم ليس وحدة مستوردة (حلّها المحمِّل) ولا متغيراً
            qualifier = callee.obj_expr.name
            self.raise_error(
                f"'{qualifier}' is not a module imported in this file", callee.obj_expr,
                hint=getattr(node, "not_module_hint", None)
                or "a call after a dot (name.function(...)) is for an imported module's functions, or for a field of a func(...) type.",
                length=len(qualifier),
            )
        text = callee_text(callee)
        ftype = self.analyze_value(callee)
        if ftype == UNKNOWN:
            for a in node.args:
                self.analyze_value(a)
            return UNKNOWN
        if not is_function_type(ftype):
            for a in node.args:
                self.analyze_value(a)
            self.raise_error(
                f"'{text}' is of type '{type_to_arabic(ftype)}' and is not a function to call", node,
                hint="brackets () after an expression are only for a value of a func(...) type.", length=1,
            )
        return self.analyze_indirect_call(node, ftype, name=text)

    def blame_call_site(self, info, call, errors_before):
        """
        خطأ ظهر داخل دالة من ملف آخر أثناء تحليلها بأنواع وسائط هذا الاستدعاء. في دالة من المكتبة القياسية سببه وسيط المستدعي، فيُعرض عند موضع
        الاستدعاء وموضعه ملاحظة تحته. وفي ملف للمبرمج يبقى على سطره (0.25.0)؛ والمعمَّمة قد تصح بنوع دون آخر، فتُذكر معه من ناداها.
        """
        if self.module is None or info.get("module") in (None, self.module.key):
            return
        callee = self.contexts[info["module"]]["module"]
        if not callee.is_std:
            if not all(is_concrete(t) for t in info["param_specs"]):
                text = self.source_lines[call.line - 1].strip() if 1 <= call.line <= len(self.source_lines) else ""
                for inner in self.errors[errors_before:]:
                    if inner.file == callee.display or inner.path == callee.path:
                        inner.related = list(inner.related) + [related_position("call_site", call.line, call.column, file=self.module.display, path=self.module.path)]
                        inner.notes = list(inner.notes) + [f"called from {self.module.display}, line {call.line}" + (f": {text}" if text else "")]
            return
        written = getattr(call, "name", info["node"].name).rsplit(".", 1)[-1]
        for position in range(errors_before, len(self.errors)):
            inner = self.errors[position]
            lines = inner.source_code.splitlines() if inner.source_code else []
            text = lines[inner.line - 1].strip() if 1 <= inner.line <= len(lines) else ""
            where = f"in {inner.file or callee.display}, line {inner.line}" + (f": {text}" if text else "")
            blamed = self.make_error(
                inner.message, call, hint=inner.hint, length=len(written), notes=[where] + list(inner.notes),
            )
            blamed.related = [related_position(
                "origin", inner.line, inner.column, file=inner.file or callee.display,
                path=inner.path or callee.path,
            )] + list(inner.related)
            self.errors[position] = blamed

    def analyze_function_body(self, info, param_types):
        fnode = info["node"]
        saved = (self.current_scope, self.current_func, self.loop_depth, self.in_loop, self.defer_frames)
        saved_unsafe = self.unsafe_depth
        saved_narrowing, self.narrowing = self.narrowing, [{}]   # جسم الدالة لا يرى تضييق موضع الاستدعاء
        saved_bindings, self.error_bindings = self.error_bindings, [{}]
        saved_iferr = getattr(self, "iferr_depth", 0), getattr(self, "no_value", ())
        saved_places, self.places = self.__dict__.get("places"), {}
        saved_no_place, self.no_place = getattr(self, "no_place", ()), ()
        self.iferr_depth, self.no_value = 0, ()         # iferr عند المستدعي لا تخص جسم الدالة
        caller_module = self.module.key if self.module is not None else None
        # كل تغيير في الحالة داخل try: خطأ في أي موضع (ومنه RecursionError في نسخ جسم عميق) يعيدها كلها، فلا يرى
        # المستدعي defer_frames فارغة (كشفه ملف مصدر بخمسة آلاف دالة متسلسلة: IndexError يخفي RecursionError، 0.9)
        try:
            self.defer_frames = []          # خاتمه المستدعي لا تخص جسم الدالة
            self.unsafe_depth = 1 if fnode.unsafe else 0
            # جسم الدالة يُحلَّل في سياق ملفها: نصه، ونطاقه الأعلى، وما استورده هو
            self.enter_module(info.get("module"))
            self._analyze_function_body(info, fnode, param_types)
        finally:
            self.enter_module(caller_module)
            self.current_scope, self.current_func, self.loop_depth, self.in_loop, self.defer_frames = saved
            self.narrowing = saved_narrowing
            self.error_bindings = saved_bindings
            self.iferr_depth, self.no_value = saved_iferr
            self.places, self.no_place = saved_places, saved_no_place
            self.unsafe_depth = saved_unsafe
            self.current_func_ret_type = self.current_func["ret_type"] if self.current_func else None

    def _analyze_function_body(self, info, fnode, param_types):
        # الأب هو النطاق العام: الدوال ترى المتغيرات العامة المعرّفة قبل استدعائها
        self.current_scope = SymbolTable(parent=self.main_scope)
        # الدالة المعمَّمة: الجسم يُفحص بنوع إرجاع هذه النسخة لا بالمكتوب بمعاملات النوع
        ret_type = self.instance_return_type(info, param_types, fnode)
        # ومعاملات نوعها تُربط بأنواع النسخة، فنوع مكتوب في الجسم (ق قائمة[ن] = []) يكتمل (0.17.0)
        self.current_type_params = set(getattr(fnode, "type_params", ()) or ())
        self.type_param_bindings = {}
        if self.current_type_params:
            for spec, actual in zip(info["param_specs"], param_types):
                unify_type_params(spec, actual, self.type_param_bindings)
        self.current_func = {
            "name": fnode.name, "ret_type": ret_type, "node": fnode,
            "key": tuple(param_types), "global_reads": set(),
        }
        self.current_func_ret_type = ret_type
        self.loop_depth = 0
        self.in_loop = False
        if isinstance(ret_type, tuple) and is_concrete(ret_type):
            # نوع إرجاع مصرّح به كاملاً (قائمة[عدد]): معروف قبل تحليل الجسم، فتعمل العودية بلا قيود
            fnode.return_types[tuple(param_types)] = ret_type
        # لكل نسخة من الدالة (تركيبة أنواع وسائط) نسخة من جسمها تحمل أنواعها هي؛ الجسم الأصلي
        # مشترك بين النسخ فلا يصلح لحمل نوع واحد لكل تعبير.
        body = copy.deepcopy(fnode.body)
        fnode.instances[tuple(param_types)] = body
        self.assigned_stack.append({pname for pname, _ in fnode.params})
        depth = len(self.decl_frames)
        self.decl_frames.append({"vars": {}, "reads": set()})    # 0.20.0 (البند 3)
        try:
            # 0.20.0 (البند 5): المعامل للقراءة فقط، إلا ما كُتب «&النوع» فهو مرجع يُعدَّل للمستدعي
            refs = getattr(fnode, "ref_params", frozenset())
            for (pname, _), t in zip(fnode.params, param_types):
                self.current_scope.define(pname, Symbol(pname, t, read_only=pname not in refs and pname not in fnode.take_params,
                                                        by_ref=pname in refs))
            self.analyze_block(body)
            self.close_decl_frame()
        finally:
            del self.decl_frames[depth:]        # خطأ قطع الجسم قبل إغلاق الإطار
            self.assigned_stack.pop()

    # --------------------------------------------------------------- الختام

    def analyze_uncalled(self):
        """
        دوال الملف الرئيسي التي لم يستدعها شيء فيه (0.20.3): تُحلَّل بأنواعها المكتوبة كأنها مستدعاة، فخطؤها خطأ. وما
        أنواعه غير كاملة (معمَّمة، أو «q list» بلا عنصر) لا يُفحص إلا حين يستدعيه مستورد بأنواع.
        """
        for info in list(self.function_infos):
            if info["instances"] or info["ret_type"] == UNKNOWN or getattr(info["node"], "type_params", None):
                continue
            home = self.contexts.get(info.get("module"))
            if home is not None and not home["module"].is_main:
                continue
            specs = info["param_specs"]
            if any(s == UNKNOWN or not is_concrete(s) for s in specs):
                continue
            self.enter_module(info.get("module"))
            self.instantiate(info, tuple(specs), info["node"])

    def finalize(self):
        """يفحص الدوال التي لم تُستدعَ أبداً بأنواعها المعلنة؛ أخطاؤها تصبح تحذيرات."""
        for name, sdef in self.struct_defs:
            if sdef["type"] is not None:
                continue
            self.enter_module(sdef.get("module"))
            # هيكل بحقول بلا أنواع لم يُنشأ قط: لا نوع يُستنتج لها
            for field in sdef["fields"]:
                if field["type"] is None:
                    self.removed_form(
                        f"the field '{field['name']}' in the struct '{name}' has no type", field["node"],
                        hint=f"write the field's type, like: {field['name']} i64", length=len(field["name"]),
                    )
                    self.fixes.append({"module": self.module.key if self.module is not None else None, "line": field["node"].line, "kind": "field", "name": field["name"], "type": None})
        for info in self.function_infos:
            if info["instances"] or info["ret_type"] == UNKNOWN:
                continue
            specs = info["param_specs"]
            if any(not isinstance(s, str) or s == UNKNOWN for s in specs):
                continue
            home = self.contexts.get(info.get("module"))
            if home is not None and home["module"].is_std:
                continue        # وحدات المكتبة القياسية لا تُفحص دوالها غير المستدعاة (كلفة على كل برنامج)
            if home is not None and not home["module"].is_main and not self.check_unused_in_imports:
                continue
            self.enter_module(info.get("module"))
            saved_errors = self.errors
            self.errors = []
            self.unused_function_analysis = True
            try:
                self.analyze_function_body(info, list(specs))
            finally:
                self.unused_function_analysis = False
                captured = self.errors
                self.errors = saved_errors
            for e in captured:
                self.warnings.append(CompilerError(
                    f"(in a function that was never called) {e.message}", e.line, e.column, e.source_code or self.source_code,
                    kind=PHASE_SEMANTIC, hint=e.hint, length=e.length,
                    severity=SEVERITY_WARNING, notes=e.notes, file=e.file,
                ))