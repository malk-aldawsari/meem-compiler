# my_compiler/parser.py

import copy
from .lexer import tokenize, ASSIGN_OPERATORS, OPTIONAL_MARK
from .tokens import (
    TOKEN_STRING, TOKEN_CHAR, TOKEN_NUMBER, TOKEN_FLOAT,
    TOKEN_BOOL, TOKEN_NONE, TOKEN_IDENT, TOKEN_OP, TOKEN_PUNCT,
    TOKEN_INDENT, TOKEN_DEDENT, TOKEN_NEWLINE, Token
)
from .lang_types import ARABIC_TYPES, TYPE_ALIASES
from .ast_nodes import (
    TypeExpr, NumberNode, FloatNode, StringNode, CharNode, BoolNode, NoneNode,
    VarNode, IndexNode, BinaryOpNode, UnaryOpNode, ArrayNode,
    ListNode, DictNode, AssignNode, ConstAssignNode, IndexAssignNode, AugAssignNode, DerefAssignNode,
    ImportNode, BreakNode, ContinueNode, ForInNode, WhileNode, IfNode,
    CaseNode, SwitchNode, StructDefNode, StructFieldNode, StructInitNode, GetFieldNode, SetFieldNode,
    FuncDefNode, ReturnNode, FuncCallNode, ExternFuncNode, DeferNode, UnsafeBlockNode, UncheckedNode,
    NoDefaultNode, ErrorSetNode, ErrorValueNode, EnumDefNode, CallExprNode, ErrorContextNode, TryNode, IfErrNode,
    TypeArgNode, TupleNode, DestructureNode, TaggedUnionPatternNode, GenericArgsNode,
    RefNode, ZeroNode, ListPartNode, BindNode, IfNilNode,
)
from .diagnostics import CompilerError, CompilationFailed, PHASE_SYNTAX
from .builtin_funcs import BUILTINS, is_keyword_builtin

# وصف عربي لأنواع الرموز، يُستخدم في رسائل الأخطاء
TOKEN_TYPE_DESC = {
    TOKEN_STRING: "str",
    TOKEN_CHAR: "a character",
    TOKEN_NUMBER: "a number",
    TOKEN_FLOAT: "a fraction",
    TOKEN_BOOL: "a boolean value",
    TOKEN_NONE: "nil",
    TOKEN_IDENT: "a name",
    TOKEN_OP: "an operator or a bracket",
    TOKEN_PUNCT: "char",
}

# الجمل المركبة (تنتهي بكتلة) — لا يُفحص ما بعدها على نفس السطر
COMPOUND_STATEMENTS = (FuncDefNode, StructDefNode, IfNode, SwitchNode, WhileNode, ForInNode, UnsafeBlockNode,
                       ErrorSetNode, EnumDefNode, IfErrNode, IfNilNode)
# ما يُكتب بعد «خاتمه»: استدعاء أو إسناد (لا جملة تحكم ولا تعريف ولا خاتمه أخرى)
DEFERRABLE_STATEMENTS = (FuncCallNode, AssignNode, AugAssignNode, IndexAssignNode, SetFieldNode, DerefAssignNode,
                         DestructureNode)   # 0.19.0: closure _ = f()  تنظيف خطؤه يُهمل صراحةً

MAX_SYNTAX_ERRORS = 20

# كلمات تبقى اسماً عادياً مع أنها ليست سياقية في KEYWORDS: «خطأ» قيمة خطأ قبل '.' وحدها (docs/errors-design.md)
NAME_KEYWORDS = frozenset({"error"})
_RESERVED = None


OPERATOR_METHODS = frozenset({"<", "<=", ">", ">=", "==", "!=", "+", "-", "*", "/", "%"})


def reserved_words():
    """الكلمات المحجوزة: لا تكون اسماً لمتغير ولا دالة ولا معامل ولا حقل ولا هيكل (KEYWORDS غير السياقية وصيغها)."""
    global _RESERVED
    if _RESERVED is None:
        from .language import KEYWORDS      # متأخراً: language يستورد ما يستورد هذا الملف
        words = set()
        for kw in KEYWORDS:
            if not kw.contextual and kw.word not in NAME_KEYWORDS:
                words.add(kw.word)
                words.update(kw.aliases)
        _RESERVED = frozenset(words)
    return _RESERVED
# حدود صريحة للتعقيد (المحلل والمراحل التالية عودية): تجاوزها خطأ نحوي واضح لا خطأ داخلي
MAX_EXPRESSION_DEPTH = 500      # عمق تداخل الأقواس، أو طول سلسلة عمليات في تعبير واحد
MAX_BLOCK_DEPTH = 200           # عمق تداخل الكتل (اذا داخل طالما داخل داله ...)


class TooManyErrors(Exception):
    """بلغت أخطاء الصيغة حدها: يكفي ما جُمع."""


class Parser:
    def __init__(self, tokens, source_code=""):
        self.tokens = tokens
        # القوالب المعرَّفة في الملف (enum M[T]، struct P[A, B]): M[(i64, str)].just(...) أنواعٌ لا فهرس (0.25.0)
        self.generic_names = {b.value for a, b, c in zip(tokens, tokens[1:], tokens[2:]) if a.value in ("enum", "struct") and c.value == "["}
        self.pos = 0
        self.source_code = source_code
        self.errors = []
        self.expression_depth = 0
        self.block_depth = 0
        self.ended_with_block = False   # جملة انتهت بكتلة «والا اسم:» (لا سطر جديد ينتظر بعدها)
        self.enclosing_function = None      # اسم الدالة التي يُحلَّل جسمها الآن

    # محوّل 0.22 (scripts/migrate_0_23.py) يقرأ الصيغ القديمة: private، وfrom وwith بعد الخطأ
    legacy = False

    # ---------------------------------------------------------------- أدوات

    def peek(self, ahead=0):
        at = self.pos + ahead
        return self.tokens[at] if at < len(self.tokens) else None

    def describe(self, tok):
        if tok is None:
            return "the end of the file"
        if tok.type == TOKEN_NEWLINE:
            return "the end of the line"
        if tok.type == TOKEN_INDENT:
            return "an unexpected indentation"
        if tok.type == TOKEN_DEDENT:
            return "the end of the block"
        if tok.type == TOKEN_STRING:
            return f'the text "{tok.value}"'
        if tok.type == TOKEN_CHAR:
            return f"the character '{tok.value}'"
        if tok.type == TOKEN_NONE:
            return "'nil'"
        if tok.type == TOKEN_BOOL:
            return "'true'" if tok.value else "'false'"
        return f"'{tok.value}'"

    def _tok_length(self, tok):
        if tok is None:
            return 1
        if tok.type in (TOKEN_NEWLINE, TOKEN_INDENT, TOKEN_DEDENT):
            return 1
        if tok.type == TOKEN_STRING:
            return len(str(tok.value)) + 2
        if tok.type == TOKEN_NONE:
            return len("nil")
        if tok.type == TOKEN_BOOL:
            return len("true") if tok.value else len("false")
        return max(1, len(str(tok.value)))

    def error(self, message, tok=None, hint=None):
        """يبني خطأً نحوياً مع موضع الرمز (استخدمه مع raise)."""
        if tok is None:
            tok = self.peek()
        if tok is None and self.tokens:
            tok = self.tokens[-1]
        line = tok.line if tok else 0
        column = tok.column if tok else 0
        return CompilerError(
            message, line, column, self.source_code,
            kind=PHASE_SYNTAX, hint=hint, length=self._tok_length(tok),
        )

    def consume(self, expected_type=None, expected_val=None, hint=None, what=None):
        tok = self.peek()
        if expected_val is not None:
            expected_desc = what or f"'{expected_val}'"
        elif expected_type:
            expected_desc = what or TOKEN_TYPE_DESC.get(expected_type, str(expected_type))
        else:
            expected_desc = what or "char"

        if not tok:
            raise self.error(f"the file ended before the statement was complete: expected {expected_desc}", hint=hint)
        if (expected_type and tok.type != expected_type) or \
           (expected_val is not None and tok.value != expected_val):
            if tok.type == TOKEN_NEWLINE:
                raise self.error(f"the line ended abruptly: expected {expected_desc}", tok, hint)
            raise self.error(f"expected {expected_desc} but found {self.describe(tok)}", tok, hint)
        self.pos += 1
        return tok

    def check_name(self, tok):
        """رمز اسمٍ يعرّفه البرنامج أو يستعمله قيمة: الكلمة المحجوزة لا تكون اسماً."""
        if tok is not None and tok.type == TOKEN_IDENT and tok.value in reserved_words():
            raise self.error(f"'{tok.value}' is a reserved word and cannot be a name", tok,
                             hint=f"name it {tok.value}_ or a name that says what is in it.")
        return tok

    def binding(self, tok):
        """
        اسم متغير أو معامل أو ثابت (لا حقل): اسم دالة مدمجة لا تُستدعى إلا بقوسين (اطبع، طول، اضف) لا يكونه (0.14.0)،
        لأن كل ذكر له بلا قوسين يُقرأ استدعاءً ناقصاً. كان يُقبل معاملاً ثم ينكسر أول استعمال له برسالة لا تذكر السبب.
        """
        if tok is not None and tok.type == TOKEN_IDENT and is_keyword_builtin(tok.value):
            raise self.error(f"'{tok.value}' is a builtin's name and cannot be the name of a variable or a parameter", tok,
                             hint=f"give it another name ({tok.value}_ or a name that says what is in it); and {tok.value}(...) stays the builtin. A struct field with this name is fine (x.{tok.value}).")
        return tok

    def name(self, what=None, hint=None):
        """يستهلك اسماً يعرّفه البرنامج (متغير، دالة، معامل، حقل، هيكل، تعداد وأعضاؤه، خطأ، اسم مستعار)."""
        return self.check_name(self.consume(TOKEN_IDENT, what=what, hint=hint))

    def extra_comma_error(self, comma_tok, call_name):
        return self.error(
            f"an extra comma in the arguments of '{call_name}': there is no value after it" if comma_tok is not self.peek()
            else f"an extra comma in the arguments of '{call_name}': there is no value before it",
            comma_tok,
            hint=f"remove the extra comma, or add the missing value. For example: {call_name}(value, value)",
        )

    def parse_type(self, what, hint=None, allow_ref=False):
        """النوع المكتوب، وبعده «؟» للنوع الاختياري (منذ 0.11.0): نص؟   قائمة[عدد]؟   !نص؟

        و0.20.0 (البند 5): «&النوع» في معامل دالة وحده — معامل يُعدَّل فيظهر تعديله عند المستدعي.
        """
        if self.is_op("&"):
            amp = self.peek()
            if not allow_ref:
                raise self.error(
                    "'&T' is only written in a function parameter", amp,
                    hint="'&' marks a parameter that the function changes for its caller: "
                         "func move(p &point). A variable, a field and a return type are written without '&'.",
                )
            self.consume(TOKEN_OP, "&")
            inner = self.parse_type(what, hint, allow_ref=True)
            if getattr(inner, "by_ref", False):
                raise self.error("'&' once: a reference is not a reference again", amp,
                                 hint="write the parameter like this:  q &list[i64]")
            if getattr(inner, "take", False):
                raise self.error("'&' and 'take' are not written together", amp, hint="'&T' changes the caller's value, and 'take T' takes it over. write one of them.")
            texpr = inner.marked(amp.line, amp.column, by_ref=True)
            texpr.ref_column = amp.column
            return texpr
        tok, after = self.peek(), self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if tok is not None and tok.type == TOKEN_IDENT and tok.value == "take" and after is not None and (
                after.type == TOKEN_IDENT or after.type == TOKEN_OP and after.value in ("(", "&")):
            # unit take Unit (0.25.0): كلمة سياقية قبل النوع وحده؛ و«take» نفسها اسم عادي في غير هذا الموضع
            if not allow_ref:
                raise self.error("'take T' is only written in a function parameter", tok,
                                 hint="a parameter 'unit take Unit' takes the value over from the caller. a variable, a field and a return type own what is in them already.")
            self.consume(TOKEN_IDENT)
            if self.is_op("&"):
                raise self.error("'&' and 'take' are not written together", self.peek(), hint="'&T' changes the caller's value, and 'take T' takes it over. write one of them.")
            return self.parse_type(what, hint).marked(tok.line, tok.column, take=True)
        texpr = self._parse_type_base(what, hint)
        if self.is_punct(OPTIONAL_MARK) and not getattr(texpr, "fallible", False):
            mark = self.consume(TOKEN_PUNCT, OPTIONAL_MARK)
            texpr = TypeExpr("?", [texpr], line=texpr.line, column=texpr.column, optional=True)
            if self.is_punct(OPTIONAL_MARK):
                raise self.error("'?' once: an optional type is not optional again", self.peek(),
                                 hint="write T? once: its value is either of type T or nil.")
            texpr.mark_column = mark.column
        return texpr

    def void_error(self, tok):
        """0.20.2 (قرار المالك): «void» حُذفت من اللغة: الدالة التي لا ترجع شيئاً تُكتب بلا نوع إرجاع."""
        return self.error(
            "remove 'void': a function with no return type returns nothing", tok,
            hint="write  func f():  and  func(str)  for a function type. "
                 "scripts/migrate_0_20.py --only=void removes it from a file or a whole tree.",
        )

    def _is_bare_error_optional(self):
        """هل الموضع «error?» بلا اسم؟ (قناة الخطأ في نوع الإرجاع، 0.19.0)"""
        first, second = self.peek(), self.peek(1)
        if not (first and first.type == TOKEN_IDENT and first.value == "error"):
            return False
        return bool(second) and second.type == TOKEN_PUNCT and second.value == OPTIONAL_MARK

    def tagged_pattern_names(self):
        """كم اسماً قبل قوس نمط التعداد الموسوم في الموضع الجاري: 2 (تعداد.عضو) أو 3 (وحدة.تعداد.عضو)، أو 0 لغيره."""
        for count in (2, 3):
            window = self.tokens[self.pos:self.pos + 2 * count]
            if len(window) == 2 * count and window[-1].type == TOKEN_OP and window[-1].value == "(" \
                    and all(t.type == TOKEN_IDENT for t in window[:-1:2]) \
                    and all(t.type == TOKEN_PUNCT and t.value == "." for t in window[1:-1:2]):
                return count
        return 0

    def parse_tagged_pattern(self, count):
        tokens = []
        for index in range(count):
            if index:
                self.consume(TOKEN_PUNCT, ".")
            tokens.append(self.consume(TOKEN_IDENT))
        self.consume(TOKEN_OP, "(")
        hint = f"case {'.'.join(t.value for t in tokens)}(binding1, binding2): names for the fields, or _"
        bindings, positions = [], []
        while not self.is_op(")"):
            if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "_":
                tok = self.consume(TOKEN_IDENT, "_")
            else:
                tok = self.name(what="a binding name in the case's payload", hint=hint)
            bindings.append(tok.value)
            positions.append((tok.line, tok.column))
            if not self.is_punct(","):
                break
            self.consume(TOKEN_PUNCT, ",")
        self.consume(TOKEN_OP, ")", hint=hint)
        enum_tok, member_tok = tokens[-2:]
        pattern = TaggedUnionPatternNode(enum_tok.value, member_tok.value, bindings, line=enum_tok.line, column=enum_tok.column)
        pattern.binding_positions = positions
        pattern.member_position = (member_tok.line, member_tok.column)
        if count == 3:
            pattern.qualifier = tokens[0].value
            pattern.qualifier_column = tokens[0].column
        return pattern

    def return_type_is_omitted(self):
        """
        هل انتهى التوقيع بعد «)» بلا نوع إرجاع (0.20.1)؟ أي «:» في تعريف، أو «as "اسم"» أو آخر السطر في extern،
        أو ما يلي نوع الدالة func(str) حيث كُتب (0.20.2): «,» و«)» و«]» و«=» و«?».
        """
        tok = self.peek()
        if tok is None or tok.type == TOKEN_NEWLINE:
            return True
        if tok.type in (TOKEN_PUNCT, TOKEN_OP) and tok.value in (":", ",", ")", "]", "=", OPTIONAL_MARK):
            return True
        after = self.peek(1)
        return (tok.type == TOKEN_IDENT and tok.value == "as"
                and after is not None and after.type == TOKEN_STRING)

    def parse_return_type(self):
        """
        نوع الإرجاع (0.19.0، docs/design-errors-go.md): قيمة، أو قيم مسمّاة، وقد ينتهي بـ«error?»
        بلا اسم فتكون الدالة قد تفشل:

            i64                        قيمة لا تفشل
            error?                     خطأ وحده
            (i64, error?)              قيمة وخطأ (اسم القيمة اختياري حين تكون وحدها)
            (min i64, max i64, error?) قيمتان مسمّاتان وخطأ
            (quotient i64, rest i64)   صفّ لا يفشل، كما كان

        و«error?» **باسم** حقلٌ عادي قيمته خطأ، لا قناة خطأ.
        """
        hint = ("write the return type (i64, str, list[i64]), nothing for a function that returns no value, or values and a trailing error:  "
                "(i64, error?)   (min i64, max i64, error?)   error?")
        if self._is_bare_error_optional():
            tok = self.peek()
            self.consume(TOKEN_IDENT)
            self.consume(TOKEN_PUNCT, OPTIONAL_MARK)
            return TypeExpr("!", [TypeExpr("void", [], line=tok.line, column=tok.column)],
                            line=tok.line, column=tok.column, fallible=True, error_set=None)
        if not self.is_op("("):
            return self.parse_type("the return type after ')'", hint=hint)

        open_tok = self.consume(TOKEN_OP, "(")
        names, types, fails = [], [], False
        while True:
            if self._is_bare_error_optional():
                self.consume(TOKEN_IDENT)
                self.consume(TOKEN_PUNCT, OPTIONAL_MARK)
                fails = True
                if self.is_punct(","):
                    raise self.error("'error?' comes last in the return type", self.peek(), hint=hint)
                break
            # «اسم نوع»: اسمٌ يتبعه بداية نوع (اسم آخر، أو «(» لصفّ). و«list[str]» نوع بلا اسم
            after = self.peek(1)
            named = bool(self.peek() and self.peek().type == TOKEN_IDENT and after is not None
                         and (after.type == TOKEN_IDENT
                              or (after.type == TOKEN_OP and after.value == "(")))
            name = None
            if named:
                name = self.name(what="a field name in the return type", hint=hint).value
                if name in names:
                    raise self.error(f"the field '{name}' is repeated in the return type", self.peek(), hint=hint)
            names.append(name)
            types.append(self.parse_type(f"the type of '{name}' in the return type" if name
                                         else "a type in the return type", hint))
            if not self.is_punct(","):
                break
            self.consume(TOKEN_PUNCT, ",")
        self.consume(TOKEN_OP, ")", hint=hint)

        if not fails:
            if len(types) < 2:
                raise self.error("a tuple has two fields or more", open_tok,
                                 hint="for one value write its type alone; and a tuple:  (quotient i64, rest i64)")
            return TypeExpr("()", types, line=open_tok.line, column=open_tok.column, fields=self.tuple_names(names, open_tok))

        if not types:                       # (error?) وحدها: كـerror? المجرّدة
            inner = TypeExpr("void", [], line=open_tok.line, column=open_tok.column)
        elif len(types) == 1:
            inner = types[0]
        else:
            inner = TypeExpr("()", types, line=open_tok.line, column=open_tok.column, fields=self.tuple_names(names, open_tok))
        return TypeExpr("!", [inner], line=open_tok.line, column=open_tok.column, fallible=True, error_set=None)

    def parse_tuple_type(self, what):
        """
        نوع الصف (0.14.0، design-types-survey القرار 2): (خارج عدد64, باقي عدد64)، حقلان فأكثر بأسماء وأنواع. يُكتب حيث يُكتب
        نوع: نوع إرجاع، ومتغير، ومعامل، وعنصر قائمة.
        """
        tuple_hint = "a tuple is written with its field names and types:  (quotient i64, rest i64)"
        open_tok = self.consume(TOKEN_OP, "(")
        names, types = [], []
        while True:
            after = self.peek(1)
            named = bool(self.peek() and self.peek().type == TOKEN_IDENT and after is not None
                         and (after.type == TOKEN_IDENT or (after.type == TOKEN_OP and after.value == "(")))
            name = None
            if named:
                name_tok = self.name(what="a field name in the tuple", hint=tuple_hint)
                name = name_tok.value
                if name in names:
                    raise self.error(f"the field '{name}' is repeated in the tuple", name_tok, hint=tuple_hint)
            names.append(name)
            types.append(self.parse_type(f"the type of '{name}' in the tuple" if name else "a type in the tuple", tuple_hint))
            if not self.is_punct(","):
                break
            self.consume(TOKEN_PUNCT, ",")
        self.consume(TOKEN_OP, ")", hint=tuple_hint)
        if len(types) < 2:
            raise self.error("a tuple has two fields or more", open_tok, hint="for one value write its type alone, with no brackets.")
        return TypeExpr("()", types, line=open_tok.line, column=open_tok.column, fields=self.tuple_names(names, open_tok))

    def tuple_names(self, names, open_tok):
        """أسماء حقول صف: كلها مكتوبة، أو لا اسم لشيء منها فأرقامها (0، 1، ...)."""
        if all(name is None for name in names):
            return [str(i) for i in range(len(names))]
        if any(name is None for name in names):
            raise self.error("in a tuple either every field has a name or none has", open_tok,
                             hint="write:  (i64, str)   or   (count i64, name str)")
        return names

    def _parse_type_base(self, what, hint=None):
        """
        نوع مكتوب: اسم (عدد، نقطة) أو حاوية بأنواع عناصرها:
            قائمة[عدد]   قاموس[نص, عدد]   مصفوفة[عدد, 3]   قائمة[قائمة[كسر]]
        """
        if self.is_op("!"):
            # 0.19.0: «!ن» أُزيل — الخطأ قيمة إرجاع أخيرة
            raise self.error("the '!T' return type was removed in 0.19.0", self.peek(),
                             hint="write the values and a trailing error:  (i64, error?)   "
                                  "or  error?  for a function with no value   "
                                  "(scripts/err2go.py converts a 0.18 program)")
            bang = self.consume(TOKEN_OP, "!")
            error_set = None
            if self.is_punct("{"):
                # !{ا, ب} ن: الأخطاء التي قد ترجعها الدالة (0.11.0، docs/design-0.11.md القسم 2.7)
                self.consume(TOKEN_PUNCT, "{")
                set_hint = "the form is:  func f(...) !{NotFound, PermissionDenied} str:"
                error_set = []
                if not self.is_punct("}"):
                    while True:
                        error_set.append(self.consume(TOKEN_IDENT, what="an error name in the set", hint=set_hint).value)
                        if not self.is_punct(","):
                            break
                        self.consume(TOKEN_PUNCT, ",")
                self.consume(TOKEN_PUNCT, "}", hint=set_hint)
            inner = self.parse_type(what, hint)
            return TypeExpr("!", [inner], line=bang.line, column=bang.column, fallible=True, error_set=error_set)
        if self.is_op("("):
            return self.parse_tuple_type(what)
        name_tok = self.consume(TOKEN_IDENT, what=what, hint=hint)
        if name_tok.value == "void" and not self.is_punct("."):
            raise self.void_error(name_tok)
        if name_tok.value == "func" and self.is_op("("):
            # نوع الدالة: داله(نوع, ...) نوع_الإرجاع  (مؤشر دالة)
            fn_hint = "a function type is written: func(i64, str) f64 (the parameter types with no names, and then the return type if there is one)"
            self.consume(TOKEN_OP, "(")
            params = []
            if not self.is_op(")"):
                while True:
                    params.append(self.parse_type("a parameter type in a function type", fn_hint))
                    if self.is_punct(","):
                        self.consume(TOKEN_PUNCT, ",")
                    else:
                        break
            self.consume(TOKEN_OP, ")", hint=fn_hint)
            # 0.19.0: مؤشر دالة قد تفشل: func(i64) (i64, error?)  و func(str) error?
            # 0.20.2: ونوع الإرجاع اختياري كما في التعريف: func(str) لا ترجع شيئاً
            ret = (TypeExpr("void", line=name_tok.line, column=name_tok.column)
                   if self.return_type_is_omitted() else self.parse_return_type())
            return TypeExpr("func", params + [ret], line=name_tok.line, column=name_tok.column, function=True)
        qualifier, start_tok = None, name_tok
        after_dot = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if self.is_punct(".") and after_dot is not None and after_dot.type == TOKEN_IDENT:
            # نوع مؤهَّل: وحدة.هيكل، ومعمَّماً كذلك: وحدة.كومة[عدد64] (0.17.3)
            self.consume(TOKEN_PUNCT, ".")
            qualifier = name_tok.value
            name_tok = self.consume(TOKEN_IDENT)
        args = []
        if self.is_punct("["):
            self.consume(TOKEN_PUNCT, "[")
            type_hint = "examples: list[i64]   map[str, i64]   array[i64, 3]"
            while True:
                tok = self.peek()
                if tok is not None and tok.type == TOKEN_NUMBER:
                    args.append(self.consume(TOKEN_NUMBER).value)       # حجم المصفوفة
                else:
                    args.append(self.parse_type(f"a type inside '{name_tok.value}[...]'", type_hint))
                if self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                else:
                    break
            self.consume(TOKEN_PUNCT, "]", hint=f"did you forget to close the type '{name_tok.value}[...]' with ']'? {type_hint}")
        return TypeExpr(name_tok.value, args, line=start_tok.line, column=name_tok.column, qualifier=qualifier)

    def parse_struct_field(self):
        """حقل هيكل:  الاسم النوع   أو   الاسم النوع = قيمة_افتراضية   (والقديمة: الاسم [= قيمة])."""
        field_hint = "a field is written:  name type   or   name type = default_value"
        name_tok = self.peek()
        if name_tok.type != TOKEN_IDENT:
            raise self.error("an invalid field definition inside the struct", name_tok, hint=field_hint)
        self.name()
        type_expr = None
        if self.peek() and (self.peek().type == TOKEN_IDENT or self.is_op("&") or self.is_op("(")):
            # 0.20.0 (البند 5): «&» هنا تصل parse_type فتقول إنها للمعامل وحده (لا «حقل غير صالح»)
            type_expr = self.parse_type(f"the type of the field '{name_tok.value}'")
        default = None
        if self.is_punct("="):
            self.consume(TOKEN_PUNCT, "=")
            default = self.parse_expression()
        end = self.peek()
        if end is not None and end.type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
            raise self.error("an invalid field definition inside the struct", end, hint=field_hint)
        return StructFieldNode(name_tok.value, type_expr, default, line=name_tok.line, column=name_tok.column)

    def try_generic_args(self, node, bracket_tok):
        """
        معاملات نوع صريحة بأكثر من نوع بعد اسم (0.16.0): زوج[نص, عدد64](...). الفاصلة داخل '[' بعد اسم
        ليست فهرسة (الفهرسة فهرس واحد)، فتُقرأ أنواعاً. ترجع العقدة، أو None فتُقرأ فهرسةً كما كانت.
        '[' مستهلكة مسبقاً؛ وعند الفشل يُستعاد الموضع إلى ما بعدها.
        """
        qualifier = None
        if isinstance(node, GetFieldNode) and isinstance(node.obj_expr, VarNode):
            qualifier = node.obj_expr           # وحدة.زوج[نص, عدد64](...) (0.21.0)
        elif not isinstance(node, VarNode):
            return None
        save = self.pos
        try:
            texprs = []
            while True:
                texprs.append(self.parse_type("an explicit type parameter"))
                if self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                    continue
                break
            if len(texprs) < 2 and not (self.only_a_type(save) or qualifier is None and node.name in self.generic_names) or not self.is_punct("]"):
                self.pos = save
                return None
            self.consume(TOKEN_PUNCT, "]")
            # يتبعها '(' لبناء هيكل، أو '.' لعضو تعداد معمَّم (اما[نص, عدد64].يسار(...))
            after = self.peek()
            if not (self.is_op("(") or (after is not None and after.type == TOKEN_PUNCT and after.value == ".")):
                self.pos = save
                return None
        except CompilerError:
            self.pos = save
            return None
        return GenericArgsNode(node.name if qualifier is None else node.field_name, texprs, line=bracket_tok.line,
                               column=bracket_tok.column, qualifier=qualifier)

    def only_a_type(self, start):
        """هل ما بين start والموضع الحالي نوعٌ لا يكون تعبيراً: فيه ؟، أو فاصلة بين [ ]، أو يبدأ بـdynlist وdynmap؟ M[i64?].just(1) (0.25.0)."""
        tokens = self.tokens[start:self.pos]
        inside = 0
        for tok in tokens:
            if tok.type == TOKEN_PUNCT and tok.value in "[]":
                inside += 1 if tok.value == "[" else -1
            if tok.value == "?" or tok.value == "," and inside:
                return True
        return tokens[0].value in ("dynlist", "dynmap")

    def parse_type_params(self, example):
        """
        معاملات النوع بين قوسين مربعين بعد اسم دالة أو هيكل أو تعداد: [T, U]. ومنذ 0.20.0 (البند 4)
        بلا قيود: المعمَّمة تُفحص عند الاستعمال لا عند التعريف.
        يرجع (الأسماء، مواضعها). والمواضع بترتيب الأسماء، كل منها (سطر، عمود)، فتشير رسائل الخطأ
        إلى المعامل المخطئ نفسه لا إلى أول السطر (0.17.1).
        """
        type_params, sites = [], []
        if self.is_punct("["):
            self.consume(TOKEN_PUNCT, "[")
            tp_hint = f"the type parameters are names separated by commas: {example}"
            while True:
                tp_tok = self.name(what="a type-parameter name", hint=tp_hint)
                type_params.append(tp_tok.value)
                sites.append((tp_tok.line, tp_tok.column))
                self.reject_impl(tp_tok.value)      # 0.20.0 (البند 4): لا قيود على معاملات النوع
                if self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                elif self.is_punct("]"):
                    break
                else:
                    raise self.error("expected ',' or ']' after the type-parameter name", self.peek() or tp_tok, hint=tp_hint)
            self.consume(TOKEN_PUNCT, "]", hint="did you forget to close the type parameters with ']'?")
        return type_params, sites

    def operator_or_name(self, hint):
        "a function name: an ordinary name, or an operator name (func < and func ==) as in design-numerics 8.2."
        tok = self.peek()
        if tok is not None and tok.type == TOKEN_OP and tok.value in OPERATOR_METHODS:
            return self.consume(TOKEN_OP)
        return self.name(what="the function's name", hint=hint)

    def reject_impl(self, owner):
        """
        0.20.0 (البند 4): «impl» حُذفت. تشخيص مهاجر لمن يكتب الصيغة القديمة بعد اسم نوع أو معامل نوع،
        و«impl» في غير هذا الموضع اسم عادي.
        """
        tok = self.peek()
        if tok is None or tok.type != TOKEN_IDENT or tok.value != "impl":
            return
        raise self.error(
            "'impl' was removed in 0.20.0: '==' and '<' are derived for every struct", tok,
            hint=(f"delete  impl ...  after '{owner}': the comparison is derived field by field, and a "
                  "function of your own (func == or func <) takes its place. "
                  "scripts/migrate_0_20.py converts a program written for 0.19."),
        )

    def parse_signature(self, sig_hint):
        """الاسم[ن](المعامل النوع, ...) نوع_الإرجاع — يرجع (رمز الاسم، المعاملات، نوع الإرجاع، معاملات_النوع)."""
        # اسم عادي، أو اسم عامل (داله < و داله ==): عوامل أنواع المبرمج (design-numerics 8.2)
        func_name_tok = self.operator_or_name(sig_hint)
        # معاملات النوع الصريحة: داله اكبر[ن](ا ن, ب ن) ن:
        type_params, type_sites = self.parse_type_params("func max[T](a T, b T) T:")
        self.consume(TOKEN_OP, "(", hint=sig_hint)
        params, waiting = [], []        # waiting: أسماء كُتبت بلا نوع، تأخذ النوع التالي كاملاً (0.23.0): folder, prefix str
        self.param_sites = []           # مواضع أسماء المعاملات، يأخذها من استدعى (0.20.3)
        if not self.is_op(")"):
            while True:
                param_name_tok = self.binding(self.name(what="the parameter's name", hint=sig_hint))
                if self.is_punct(","):
                    waiting.append(param_name_tok)
                    self.consume(TOKEN_PUNCT, ",")
                    continue
                if waiting and self.is_op(")"):
                    raise self.error(f"the parameter '{param_name_tok.value}' has no type", param_name_tok,
                                     hint="names with no type take the type of the parameter after them:  func f(folder, prefix str)")
                param_type = self.parse_type(
                    f"the type of the parameter '{param_name_tok.value}'",
                    hint="every parameter is written like this: name type — for example:  func add(a i64, b i64) i64:",
                    allow_ref=True,
                )
                for name_tok in waiting + [param_name_tok]:
                    params.append((name_tok.value, copy.deepcopy(param_type)))
                    self.param_sites.append((name_tok.line, name_tok.column))
                waiting = []
                if self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                else:
                    break
        close_tok = self.consume(TOKEN_OP, ")", hint="did you forget to close the parameter bracket?")
        if self.return_type_is_omitted():
            # 0.20.1 (قرار المالك): نوع الإرجاع اختياري، و«func f():» تعني void
            ret_type = TypeExpr("void", line=close_tok.line, column=close_tok.column)
            ret_type.omitted = True
        else:
            ret_type = self.parse_return_type()
        return func_name_tok, params, ret_type, type_params, type_sites

    def looks_like_old_loop(self, word):
        """رأس حلقة 0.19 ('for س in ص:' أو 'while شرط:') لا اسمٌ عادي بهذا الاسم."""
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if nxt is None:
            return False
        if word == "for":
            if nxt.type == TOKEN_IDENT or (nxt.type == TOKEN_OP and nxt.value == "("):
                save = self.pos
                self.pos += 1
                has_in = self.loop_has_in()
                self.pos = save
                return has_in
            return False
        # while: السطر ينتهي بنقطتين في المستوى الأعلى (وليس 'while = 5' ونحوه)
        depth = 0
        for tok in self.tokens[self.pos + 1:]:
            if tok.type in (TOKEN_NEWLINE, TOKEN_INDENT, TOKEN_DEDENT):
                return False
            if (tok.type == TOKEN_OP and tok.value in ("(", "[")) or (tok.type == TOKEN_PUNCT and tok.value == "["):
                depth += 1
            elif (tok.type == TOKEN_OP and tok.value in (")", "]")) or (tok.type == TOKEN_PUNCT and tok.value == "]"):
                depth -= 1
            elif depth == 0 and tok.type == TOKEN_PUNCT and tok.value == ":":
                return True
            elif depth == 0 and tok.type == TOKEN_PUNCT and tok.value in ("=", ","):
                return False
        return False

    def loop_has_in(self):
        """رأس الحلقة من موضعه الحالي: أفيه 'in' في المستوى الأعلى قبل ':' التي تُنهي السطر؟

        بها يفترق  loop عنصر in عناصر:  عن  loop شرط:  بلا تراجع. والعمق يمنع أن تُحسب 'in'
        داخل قوسين (ولا 'in' في اللغة إلا هنا، فلا حاجة إلى أكثر).
        """
        depth = 0
        for tok in self.tokens[self.pos:]:
            if tok.type == TOKEN_NEWLINE or tok.type == TOKEN_INDENT or tok.type == TOKEN_DEDENT:
                return False
            if tok.type == TOKEN_OP and tok.value in ("(", "["):
                depth += 1
            elif tok.type == TOKEN_PUNCT and tok.value == "[":
                depth += 1
            elif tok.type == TOKEN_OP and tok.value in (")", "]"):
                depth -= 1
            elif tok.type == TOKEN_PUNCT and tok.value == "]":
                depth -= 1
            elif depth == 0 and tok.type == TOKEN_PUNCT and tok.value == ":":
                return False
            elif depth == 0 and tok.type == TOKEN_IDENT and tok.value == "in":
                return True
        return False

    def is_punct(self, value):
        tok = self.peek()
        return bool(tok and tok.type == TOKEN_PUNCT and tok.value == value)

    def is_op(self, value):
        tok = self.peek()
        return bool(tok and tok.type == TOKEN_OP and tok.value == value)

    def skip_newlines(self):
        while self.peek() and self.peek().type == TOKEN_NEWLINE:
            self.pos += 1

    # ------------------------------------------------------------- البرنامج

    def parse_program(self):
        statements = []
        while self.peek():
            if self.peek().type in (TOKEN_NEWLINE, TOKEN_INDENT, TOKEN_DEDENT):
                self.pos += 1
                continue
            start = self.pos
            try:
                stmt = self.parse_statement()
                if stmt:
                    statements.append(stmt)
            except CompilerError as e:
                self.errors.append(e)
                if len(self.errors) >= MAX_SYNTAX_ERRORS:
                    break
                self.synchronize(start)
            except TooManyErrors:
                break
        if self.errors:
            failed = CompilationFailed(self.errors)
            failed.statements = statements      # ما سلم منها (0.20.3): --check و--symbols يقرآن منه
            raise failed
        return statements

    def synchronize(self, start):
        """
        بعد خطأ نحوي: نتجاوز بقية السطر، **وكتلته المضمَّنة إن فتح كتلة**، ونكمل لنجد أخطاء أخرى.
        جسم الكتلة ليس جملاً مستقلة (حقول هيكل، وأعضاء تعداد...)، فقراءته جملاً تُولّد أخطاء
        متتالية لا معنى لها (E0027 بعد E0511 مثلاً). 0.17.1.
        """
        depth, at = 0, start
        while at < len(self.tokens):            # من أول الجملة، فيُعرف كم كتلة فُتحت فيها قبل موضع الخطأ
            kind = self.tokens[at].type
            if kind == TOKEN_INDENT:
                depth += 1
            elif kind == TOKEN_DEDENT:
                if depth == 0:
                    break                       # نهاية الكتلة التي فيها الجملة
                depth -= 1
            at += 1
            if depth == 0 and at > self.pos and kind in (TOKEN_NEWLINE, TOKEN_DEDENT):
                ahead = at
                while ahead < len(self.tokens) and self.tokens[ahead].type == TOKEN_NEWLINE:
                    ahead += 1
                if ahead >= len(self.tokens) or self.tokens[ahead].type != TOKEN_INDENT:
                    break
        self.pos = max(at, start + 1)

    # --------------------------------------------------------------- الجمل

    def parse_block(self, owner_desc):
        """يقرأ جسم كتلة: إما سطراً مضمّناً أو كتلة بمسافة بادئة."""
        self.block_depth += 1
        try:
            if self.block_depth > MAX_BLOCK_DEPTH:
                raise self.error(
                    f"the blocks nest deeper than the compiler supports (more than {MAX_BLOCK_DEPTH} levels)",
                    hint="move part of the code into a function of its own.",
                )
            return self._parse_block(owner_desc)
        finally:
            self.block_depth -= 1

    def _parse_block(self, owner_desc):
        here = self.pos
        self.skip_newlines()
        body = []
        if self.peek() and self.peek().type == TOKEN_INDENT:
            self.consume(TOKEN_INDENT)
            while self.peek() and self.peek().type != TOKEN_DEDENT:
                if self.peek().type == TOKEN_NEWLINE:
                    self.pos += 1
                    continue
                start = self.pos
                try:
                    stmt = self.parse_statement()
                except CompilerError as e:
                    # خطأ الجملة لها وحدها (0.25.0): ما بعدها يُقرأ في كتلته. وكان الخروج إلى أعلى الملف يجعل كل case بعده خطأ
                    self.errors.append(e)
                    if len(self.errors) >= MAX_SYNTAX_ERRORS:
                        raise TooManyErrors() from None
                    self.synchronize(start)
                    continue
                if stmt:
                    body.append(stmt)
            if self.peek() and self.peek().type == TOKEN_DEDENT:
                self.consume(TOKEN_DEDENT)
        else:
            nxt = self.peek()
            if nxt is None or nxt.type == TOKEN_DEDENT or self.pos > here:
                # سطر جديد بلا مسافة بادئة ليس جسماً (0.25.0): كان يُقبل جسماً بصمت، فتُنفَّذ الجملة داخل الشرط وهي مكتوبة بعده
                self.pos = here
                raise self.error(
                    f"{owner_desc} needs a body (a block) after the colon",
                    nxt or self.tokens[-1],
                    hint="write the body on the next line, indented, or on the same line after ':'.",
                )
            stmt = self.parse_statement()
            if stmt:
                body.append(stmt)
        return body

    def parse_statement(self):
        tok = self.peek()
        if not tok:
            return None
        self.ended_with_block = False
        node = self._parse_statement()
        after = self.peek()
        if after is not None and after.type == TOKEN_IDENT and after.value == "iferr":
            node = self.parse_iferr(node)
        elif after is not None and after.type == TOKEN_IDENT and after.value == "ifnil" and isinstance(node, AssignNode):
            node = self.parse_ifnil(node)
        elif isinstance(node, AssignNode) and isinstance(node.value_expr, RefNode):
            node = BindNode(node.var_name, node.value_expr, None, node.expected_type, line=node.line, column=node.column)
        if node is not None and not isinstance(node, COMPOUND_STATEMENTS) and not self.ended_with_block:
            nxt = self.peek()
            if nxt is not None and nxt.type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
                raise self.error(
                    f"an unexpected token {self.describe(nxt)} after the end of the statement",
                    nxt,
                    hint="write each statement on its own line, and check the commas ',' between items and that the brackets balance.",
                )
        return node

    # ------------------------------------------------------------- نداء قد يفشل (0.23.0)

    TRY_HINT = "the form is:  x = try f()   or   try f()   or   return try f()"

    def at_try(self):
        """try قبل نداء. (و«try = 3» كلمة محجوزة اسماً، تُرفض في موضعها)"""
        tok, nxt = self.peek(), self.peek(1)
        return tok is not None and tok.type == TOKEN_IDENT and tok.value == "try" and nxt is not None \
            and not (nxt.type == TOKEN_PUNCT and nxt.value in ("=", ",") or nxt.type in (TOKEN_NEWLINE, TOKEN_DEDENT))

    def parse_value(self):
        """الطرف الأيمن من إسناد، أو ما بعد return: تعبير، أو try نداء."""
        if not self.at_try():
            return self.parse_expression()
        t_try = self.consume(TOKEN_IDENT, "try")
        call = self.parse_unary()
        if not isinstance(call, (FuncCallNode, CallExprNode)):
            raise self.error("'try' comes before a call of a function that may fail", t_try, hint=self.TRY_HINT)
        nxt = self.peek()
        if nxt is not None and nxt.type == TOKEN_IDENT and nxt.value == "iferr":
            raise self.error("'try' and 'iferr' are not written together", nxt,
                             hint="'try' passes the error to the caller, and 'iferr:' handles it here. keep one of them.")
        if nxt is not None and nxt.type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
            raise self.error("'try' takes one call, and nothing comes after it", nxt,
                             hint="take the value first:  x = try f()   and use x on the next line.")
        return TryNode(call, line=t_try.line, column=t_try.column)

    def parse_iferr(self, stmt):
        """x = f() iferr: كتلة. stmt: ما قبل iferr، جملةً."""
        t_word = self.consume(TOKEN_IDENT, "iferr")
        hint = "the form is:  x = f() iferr:   or   a, b = f() iferr:   or   f() iferr:   and then a block, with the error in err."
        expected = None
        if isinstance(stmt, (FuncCallNode, CallExprNode)):
            targets, call = [], stmt
        elif isinstance(stmt, AssignNode):
            targets, call, expected = [(stmt.var_name, stmt.line, stmt.column)], stmt.value_expr, stmt.expected_type
        elif isinstance(stmt, DestructureNode):
            targets, call = stmt.targets, stmt.value_expr
        elif isinstance(stmt, (SetFieldNode, IndexAssignNode, DerefAssignNode, AugAssignNode)):
            raise self.error("'iferr' gives its value to a name", t_word,
                             hint="take it in a name first:  x = f() iferr:   and put x in its place on the line after the block.")
        else:
            raise self.error("'iferr' comes after a call of a function that may fail", t_word, hint=hint)
        if not isinstance(call, (FuncCallNode, CallExprNode)):
            raise self.error("'iferr' comes after a call of a function that may fail", t_word, hint=hint)
        self.consume(TOKEN_PUNCT, ":", hint=hint)
        body = self.parse_block("the 'iferr' block")
        return IfErrNode(targets, call, body, expected_type=expected, line=getattr(stmt, "line", t_word.line), column=getattr(stmt, "column", t_word.column))

    def parse_ifnil(self, stmt):
        """x = &q[h] ifnil: كتلة، أو x = f() ifnil: كتلة. ifnil كلمة هنا وحدها، واسم عادي في غيره."""
        t_word = self.consume(TOKEN_IDENT, "ifnil")
        self.consume(TOKEN_PUNCT, ":", hint="the form is:  x = &units[h] ifnil:   or   x = f() ifnil:   and then a block that leaves.")
        body = self.parse_block("the 'ifnil' block")
        if stmt.expected_type is not None:
            raise self.error("'ifnil' gives the name its type", t_word, hint=f"write no type:  {stmt.var_name} = ... ifnil:")
        self.ended_with_block = True
        if isinstance(stmt.value_expr, RefNode):
            return BindNode(stmt.var_name, stmt.value_expr, body, line=stmt.line, column=stmt.column)
        return IfNilNode(stmt.var_name, stmt.value_expr, body, line=stmt.line, column=stmt.column)

    def _starts_global_decl(self):
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        after = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
        if nxt is None or nxt.type != TOKEN_IDENT:
            return False
        return not (after is not None and after.type == TOKEN_PUNCT and after.value == "=")

    def _parse_statement(self):
        tok = self.peek()
        if not tok:
            return None
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if nxt is not None and nxt.type == TOKEN_PUNCT and (nxt.value == "=" or nxt.value in ASSIGN_OPERATORS):
            # «خاتمه = 3»: كلمة محجوزة اسماً، قبل أن تُقرأ بداية جملتها. و«_ = f()» إهمال صريح (0.19.0)
            if not (tok.value == "_" and nxt.value == "="):
                self.check_name(tok)

        # استورد مكتبه   /   استورد "ادوات/نصوص"   /   استورد مكتبه باسم م
        if tok.type == TOKEN_IDENT and tok.value == "import":
            import_hint = "the form is:  import module_name   or   import \"path/file\"   and optionally after it:  as name"
            t_import = self.consume(TOKEN_IDENT, "import")
            target = self.peek()
            if target is not None and target.type == TOKEN_STRING:
                self.consume(TOKEN_STRING)
                quoted = True
            elif target is not None and target.type == TOKEN_IDENT:
                self.consume(TOKEN_IDENT)
                quoted = False
            else:
                raise self.error("expected a module name or a file path after 'import'", target or t_import, hint=import_hint)
            alias = None
            if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "as":
                self.consume(TOKEN_IDENT, "as")
                alias = self.name(what="the name after 'as'", hint=import_hint).value
            return ImportNode(target.value, quoted=quoted, alias=alias, line=t_import.line, column=t_import.column)

        # pub func ... / pub struct ... / pub const ... / pub enum ... / pub errors: (0.23.0): يراها من يستورد الملف، وما عداها له وحده
        if tok.type == TOKEN_IDENT and tok.value in ("pub", "private"):
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt is not None and nxt.type == TOKEN_IDENT and nxt.value in ("func", "struct", "cstruct", "const", "extern", "danger", "enum", "errors"):
                if tok.value == "private" and not self.legacy:
                    raise self.error("'private' was removed in 0.23.0: every definition belongs to its file alone", tok,
                                     hint="remove the word. 'pub' before a definition is what shows it to the files that import this one.")
                self.consume(TOKEN_IDENT)
                node = self._parse_statement()
                setattr(node, tok.value, True)
                return node

        # خطر:  (كتلة)   أو   خطر داله ...   — المنطقة الخطرة (docs/low-level.md). «خطر» كلمة محجوزة.
        if tok.type == TOKEN_IDENT and tok.value == "danger":
            t_unsafe = self.consume(TOKEN_IDENT, "danger")
            nxt = self.peek()
            if nxt is not None and nxt.type == TOKEN_IDENT and nxt.value == "func":
                node = self._parse_statement()
                node.unsafe = True
                return node
            self.consume(TOKEN_PUNCT, ":", hint="the form is:  danger:  then the block on the following lines, or  danger func name(...) type:")
            body = self.parse_block("a 'danger' region")
            return UnsafeBlockNode(body, line=t_unsafe.line, column=t_unsafe.column)

        # بلا_فحص حاوية[فهرس] = قيمة  (كلمة سياقية: قبل اسم فقط)
        if tok.type == TOKEN_IDENT and tok.value == "unchecked":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt is not None and nxt.type == TOKEN_IDENT:
                t_unchecked = self.consume(TOKEN_IDENT, "unchecked")
                node = self._parse_statement()
                node.unchecked = t_unchecked
                return node

        # تعريف ثابت
        if tok.type == TOKEN_IDENT and tok.value == "const":
            t_const = self.consume(TOKEN_IDENT, "const")
            var_name_tok = self.binding(self.name(
                what="a name for the constant after 'const'",
                hint="the form is:  const name = value   or   const name type = value",
            ))
            expected_type = None
            if self.peek() and self.peek().type == TOKEN_IDENT:
                expected_type = self.parse_type("the constant's type")
            self.consume(
                TOKEN_PUNCT, "=",
                hint="the form is:  const name = value",
            )
            val_expr = self.parse_expression()
            return ConstAssignNode(var_name_tok.value, val_expr, expected_type=expected_type, line=t_const.line, column=t_const.column)

        # 0.20.0 (البند 1): «global» حُذفت مع المتغيرات خارج الدوال. تشخيص مهاجر لمن يكتب الصيغة القديمة،
        # و«global» في غير هذا الموضع اسم عادي (global = 2024 متغيّر كغيره)
        if tok.type == TOKEN_IDENT and tok.value == "global" and self._starts_global_decl():
            raise self.error(
                "'global' was removed in 0.20.0: there are no variables outside the functions", tok,
                hint=("every variable lives in a function now: pass it as a parameter, take it with '&' to "
                      "change it, or make it  const  at the top level if it never changes. "
                      "scripts/migrate_0_20.py converts a program written for 0.19."),
            )

        # أمر توقف
        if tok.type == TOKEN_IDENT and tok.value == "stop":
            t = self.consume(TOKEN_IDENT, "stop")
            return BreakNode(line=t.line, column=t.column)

        # أمر تجاوز
        if tok.type == TOKEN_IDENT and tok.value == "skip":
            t = self.consume(TOKEN_IDENT, "skip")
            return ContinueNode(line=t.line, column=t.column)

        # خارجي "مكتبة" داله الاسم(المعامل النوع, ...) نوع_الإرجاع باسم "اسم_C"
        if tok.type == TOKEN_IDENT and tok.value == "extern":
            extern_hint = "the form is:  extern \"library\" func name(parameter type, ...) return_type as \"name_in_C\""
            t_extern = self.consume(TOKEN_IDENT, "extern")
            library = None
            if self.peek() and self.peek().type == TOKEN_STRING:
                library = self.consume(TOKEN_STRING).value
            self.consume(TOKEN_IDENT, "func", hint=extern_hint)
            name_tok, params, ret_type, extern_tparams, extern_sites = self.parse_signature(extern_hint)
            if extern_tparams:
                # دالة C نوع واحد بتوقيع ثابت؛ والمعمَّمة بميم تستدعيها بأنواعها الملموسة (design-generics 8)
                raise self.error(f"the extern function '{name_tok.value}' cannot be generic",
                                 Token(TOKEN_IDENT, extern_tparams[0], *extern_sites[0]),
                                 hint="remove the type parameters; a C parameter's type is written concretely.")
            c_name = None
            if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "as":
                self.consume(TOKEN_IDENT, "as")
                c_tok = self.peek()
                if c_tok is None or c_tok.type != TOKEN_STRING:
                    raise self.error("expected the function's name in C between quotes after 'as'", c_tok or t_extern,
                                     hint=extern_hint)
                c_name = self.consume(TOKEN_STRING).value
            if self.is_punct(":"):
                raise self.error("an extern function is a declaration with no body: no ':' after it", self.peek(), hint=extern_hint)
            extern = ExternFuncNode(name_tok.value, params, ret_type, library=library, c_name=c_name,
                                    line=t_extern.line, column=t_extern.column)
            extern.param_sites = self.param_sites
            extern.name_site = (name_tok.line, name_tok.column)
            return extern

        # تعريف دالة
        if tok.type == TOKEN_IDENT and tok.value == "func":
            sig_hint = "the form is:  func name(parameter type, ...) return_type:  — with no return type when it returns nothing"
            t_func = self.consume(TOKEN_IDENT, "func")
            if self.enclosing_function is not None:
                raise self.error(
                    f"nested functions are not supported: a function defined inside the function '{self.enclosing_function}'", t_func,
                    hint="define the function at the top level of the file (outside any function), and pass it what it needs as parameters.",
                )
            func_name_tok, params, ret_type, type_params, type_sites = self.parse_signature(sig_hint)
            param_sites = self.param_sites
            self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the function's definition line?")

            self.enclosing_function = func_name_tok.value
            try:
                body = self.parse_block(f"the function '{func_name_tok.value}'")
            finally:
                self.enclosing_function = None
            fn = FuncDefNode(func_name_tok.value, params, ret_type, body,
                             type_params=type_params, line=t_func.line, column=t_func.column)
            fn.type_param_sites = type_sites
            fn.param_sites = param_sites
            fn.name_site = (func_name_tok.line, func_name_tok.column)
            fn.return_omitted = getattr(ret_type, "omitted", False)
            return fn

        # تعداد الاسم:  ثم عضو في كل سطر («تعداد» محجوزة منذ 0.11.0؛ في غير هذه الصيغة خطأ الكلمة المحجوزة)
        if tok.type == TOKEN_IDENT and tok.value == "enum":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            colon = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
            # بعد الاسم ':' أو '[' لمعاملات النوع (0.16.0)، و'impl' لتشخيص الصيغة المحذوفة (0.20.0)
            if (nxt is not None and nxt.type == TOKEN_IDENT and colon is not None
                    and ((colon.type == TOKEN_PUNCT and colon.value in (":", "["))
                         or (colon.type == TOKEN_IDENT and colon.value == "impl"))):
                t_enum = self.consume(TOKEN_IDENT, "enum")
                name_tok = self.name()
                enum_type_params, enum_sites = self.parse_type_params("enum Result[T]:  then one member with a payload per line")
                self.reject_impl(name_tok.value)        # 0.20.0 (البند 4)
                self.consume(TOKEN_PUNCT, ":")
                enum_hint = ("the form is:  enum Name:   or   enum Name: u8   then one member per indented line:  name   or   name = 5")
                width = None
                if self.peek() is not None and self.peek().type == TOKEN_IDENT:
                    # تعداد لون: طبيعي8 (0.14.0): عرض العضو في الذاكرة وفي C
                    width = self.parse_type(f"the width of the enum '{name_tok.value}'", hint=enum_hint)
                self.skip_newlines()
                if not (self.peek() and self.peek().type == TOKEN_INDENT):
                    raise self.error(f"the enum '{name_tok.value}' needs at least one member on a following line", t_enum,
                                     hint=enum_hint)
                self.consume(TOKEN_INDENT)
                members, values, payloads = [], [], []
                payload_sites = []              # مواضع أسماء حقول الحمولة، للأدوات (0.20.3)
                while self.peek() and self.peek().type != TOKEN_DEDENT:
                    if self.peek().type == TOKEN_NEWLINE:
                        self.pos += 1
                        continue
                    member = self.name(what="a member name in the enum", hint=enum_hint)
                    members.append((member.value, member.line, member.column))
                    # حمولة العضو (0.15.0): دائرة(نق كسر64, طول كسر64)
                    payload, sites = [], []
                    if self.is_op("("):
                        self.consume(TOKEN_OP, "(")
                        payload_hint = f"the payload of the enum member '{member.value}': (field_name type, ...), and names of one type share it: (name, unit str)"
                        waiting = []                # (name, unit str): أسماء تأخذ النوع التالي، كالمعاملات (0.25.0)
                        while not self.is_op(")") or waiting:
                            field_tok = self.name(what="a field name in the enum member's payload", hint=payload_hint)
                            waiting.append(field_tok)
                            if self.is_punct(","):
                                self.consume(TOKEN_PUNCT, ",")
                                continue
                            field_type = self.parse_type(f"the type of the field '{field_tok.value}'", hint=payload_hint)
                            for known in waiting:
                                payload.append((known.value, field_type if known is field_tok else copy.deepcopy(field_type)))
                                sites.append((known.line, known.column))
                            waiting = []
                            if self.is_punct(","):
                                self.consume(TOKEN_PUNCT, ",")
                            else:
                                break
                        self.consume(TOKEN_OP, ")", hint=payload_hint)
                    payloads.append(payload)
                    payload_sites.append(sites)
                    value = None
                    if self.is_punct("="):
                        # احمر = 5 (0.14.0): عدد صحيح حرفي، بإشارة سالبة اختيارية (والسداسي 0x...)
                        self.consume(TOKEN_PUNCT, "=")
                        negative = False
                        if self.peek() is not None and self.peek().type == TOKEN_OP and self.peek().value == "-":
                            self.consume(TOKEN_OP, "-")
                            negative = True
                        number = self.peek()
                        if number is None or number.type != TOKEN_NUMBER:
                            raise self.error(f"the value of the enum member '{member.value}' is an integer literal", number or member,
                                             hint="like:  red = 5   or   lowest = -1   or   flag = 0x10")
                        self.consume(TOKEN_NUMBER)
                        value = -number.value if negative else number.value
                    values.append(value)
                    end = self.peek()
                    if end is not None and end.type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
                        raise self.error("one member per line: name, or name(field type), or name = value", end,
                                         hint=enum_hint)
                if self.peek() and self.peek().type == TOKEN_DEDENT:
                    self.consume(TOKEN_DEDENT)
                enum_node = EnumDefNode(name_tok.value, members, line=t_enum.line, column=t_enum.column,
                                        values=values, width=width, payloads=payloads,
                                        type_params=enum_type_params)
                enum_node.type_param_sites = enum_sites
                enum_node.payload_sites = payload_sites
                enum_node.name_site = (name_tok.line, name_tok.column)
                return enum_node

        # 0.20.0 (البند 4): trait وimpl حُذفتا. تشخيص مهاجر لمن يكتب الصيغة القديمة
        # («trait» و«impl» اسمان عاديان في غير هذين الموضعين)
        nxt2 = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        after2 = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
        if (tok.type == TOKEN_IDENT and tok.value == "trait"
                and nxt2 is not None and nxt2.type == TOKEN_IDENT
                and after2 is not None and ((after2.type == TOKEN_PUNCT and after2.value in (":", "["))
                                            or (after2.type == TOKEN_IDENT and after2.value == "impl"))):
            raise self.error(
                "'trait' was removed in 0.20.0: '==' and '<' are derived for every struct", tok,
                hint=("delete the trait and its implementations: the comparison of a struct is derived field "
                      "by field in order, and a generic function takes its type parameter with no constraint. "
                      "scripts/migrate_0_20.py converts a program written for 0.19."),
            )
        if (tok.type == TOKEN_IDENT and tok.value not in reserved_words()
                and nxt2 is not None and nxt2.type == TOKEN_IDENT and nxt2.value == "impl"):
            self.reject_impl(tok.value)

        # اخطاء:  ثم اسم خطأ في كل سطر («اخطاء» محجوزة منذ 0.11.0)
        if tok.type == TOKEN_IDENT and tok.value == "errors":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            after_colon = self.tokens[self.pos + 2] if self.pos + 2 < len(self.tokens) else None
            if (nxt is not None and nxt.type == TOKEN_PUNCT and nxt.value == ":"
                    and (after_colon is None or after_colon.type == TOKEN_NEWLINE)):
                t_set = self.consume(TOKEN_IDENT, "errors")
                self.consume(TOKEN_PUNCT, ":")
                set_hint = "the form is:  errors:  then one error name per indented line"
                self.skip_newlines()
                names = []
                if not (self.peek() and self.peek().type == TOKEN_INDENT):
                    raise self.error("'errors:' needs at least one error name on a following line", t_set, hint=set_hint)
                self.consume(TOKEN_INDENT)
                while self.peek() and self.peek().type != TOKEN_DEDENT:
                    if self.peek().type == TOKEN_NEWLINE:
                        self.pos += 1
                        continue
                    name_tok = self.name(what="an error name", hint=set_hint)
                    names.append((name_tok.value, name_tok.line, name_tok.column))
                    end = self.peek()
                    if end is not None and end.type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
                        raise self.error("one error name per line", end, hint=set_hint)
                if self.peek() and self.peek().type == TOKEN_DEDENT:
                    self.consume(TOKEN_DEDENT)
                return ErrorSetNode(names, line=t_set.line, column=t_set.column)

        # بلا_افتراضي وحدها في سطر: ترويسة الوحدة (كلمة سياقية: اسم عادي في غير هذه الصيغة)
        if tok.type == TOKEN_IDENT and tok.value == "no_default":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt is None or nxt.type in (TOKEN_NEWLINE, TOKEN_DEDENT):
                t_mode = self.consume(TOKEN_IDENT, "no_default")
                return NoDefaultNode(line=t_mode.line, column=t_mode.column)

        # خاتمه جملة: استدعاء أو إسناد يُؤجَّل إلى الخروج من الكتلة
        if tok.type == TOKEN_IDENT and tok.value == "err_closure" and self.peek(1) is not None \
                and self.peek(1).type == TOKEN_IDENT:
            raise self.error("'err_closure' was removed in 0.19.0", tok,
                             hint="write what it did inside the block:  f() iferr:   then the cleanup, and  return err")
        if tok.type == TOKEN_IDENT and tok.value == "closure":
            t_defer = self.consume(TOKEN_IDENT, tok.value)
            defer_hint = ("the form is:  closure x = 0   or   closure cleanup(...)   or, for a cleanup that may fail, "
                          "closure _ = fs.close(w)  (its error is dropped on purpose). inside danger also  closure free(p)")
            nxt = self.peek()
            if nxt is None or nxt.type in (TOKEN_NEWLINE, TOKEN_DEDENT):
                raise self.error("expected a call or an assignment after 'closure'", t_defer, hint=defer_hint)
            stmt = self._parse_statement()
            deferrable = isinstance(stmt, DEFERRABLE_STATEMENTS)
            if not deferrable:
                raise self.error("after 'closure' comes one simple statement: a function call or an assignment", t_defer, hint=defer_hint)
            return DeferNode(stmt, line=t_defer.line, column=t_defer.column)

        # أمر الإرجاع
        if tok.type == TOKEN_IDENT and tok.value == "return":
            t_ret = self.consume(TOKEN_IDENT, "return")
            exprs, bracket = [], self.peek()
            if self.peek() and self.peek().type not in (TOKEN_NEWLINE, TOKEN_DEDENT):
                exprs.append(self.parse_value())
                while self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                    exprs.append(self.parse_expression())
            if len(exprs) > 1:                  # return a, b: قيمة واحدة هي الصف (0.23.0)
                return ReturnNode(TupleNode(exprs, line=exprs[0].line, column=exprs[0].column), line=t_ret.line, column=t_ret.column, multi=True)
            if exprs and isinstance(exprs[0], TupleNode) and not self.legacy:
                raise self.error("the values of 'return' are written with no brackets", bracket,
                                 hint="write:  return a, b")
            return ReturnNode(exprs[0] if exprs else None, line=t_ret.line, column=t_ret.column)

        # تعريف هيكل
        # هيكل_سي [معبّأ] الاسم: هيكل بتخطيط C (docs/low-level.md)
        # (كلمة سياقية: تبقى اسماً عادياً إلا وبعدها اسم)
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if tok.type == TOKEN_IDENT and (tok.value == "struct" or (
                tok.value == "cstruct" and nxt is not None and nxt.type == TOKEN_IDENT)):
            t_struct = self.consume(TOKEN_IDENT, tok.value)
            c_layout = tok.value == "cstruct"
            packed = False
            after = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if (c_layout and self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "packed"
                    and after is not None and after.type == TOKEN_IDENT):
                self.consume(TOKEN_IDENT, "packed")
                packed = True
            struct_name_tok = self.name(
                what=f"a struct name after '{tok.value}'",
                hint="the form is:  cstruct Name:   or   cstruct packed Name:" if c_layout else "the form is:  struct Name:",
            )
            # معاملات النوع [ن, م] للهياكل المعمَّمة (0.16.0): هيكل زوج[ا, ب]:
            type_params, struct_sites = self.parse_type_params("struct Pair[A, B]: and then one field with its type per line")
            if type_params and c_layout:
                raise self.error(f"the cstruct '{struct_name_tok.value}' cannot be generic",
                                 Token(TOKEN_IDENT, type_params[0], *struct_sites[0]),
                                 hint="a C layout is one type of a fixed size; generics are Meem's own.")
            self.reject_impl(struct_name_tok.value)     # 0.20.0 (البند 4): لا إعلان تحقيق
            nxt_tok = self.peek()
            if c_layout and (nxt_tok is None or nxt_tok.type in (TOKEN_NEWLINE, TOKEN_DEDENT)):
                # هيكل_سي ملف_c  (بلا نقطتين ولا حقول، 0.14.0): نوع C مبهم، كـ struct FILE; في C. يُستعمل مؤشراً وحده
                if packed:
                    raise self.error("an opaque struct with no fields cannot be packed", t_struct,
                                     hint=f"remove 'packed': cstruct {struct_name_tok.value}")
                struct = StructDefNode(struct_name_tok.value, [], line=t_struct.line, column=t_struct.column)
                struct.c_layout, struct.opaque = True, True
                struct.name_site = (struct_name_tok.line, struct_name_tok.column)
                return struct
            self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the struct's definition line? (and a cstruct with no body is an opaque type)")

            self.skip_newlines()

            fields = []
            if self.peek() and self.peek().type == TOKEN_INDENT:
                self.consume(TOKEN_INDENT)
                while self.peek() and self.peek().type != TOKEN_DEDENT:
                    if self.peek().type == TOKEN_NEWLINE:
                        self.pos += 1
                        continue
                    fields.append(self.parse_struct_field())
                if self.peek() and self.peek().type == TOKEN_DEDENT:
                    self.consume(TOKEN_DEDENT)

            struct = StructDefNode(struct_name_tok.value, fields, line=t_struct.line, column=t_struct.column)
            struct.c_layout, struct.packed = c_layout, packed
            struct.type_params = type_params
            struct.type_param_sites = struct_sites
            struct.name_site = (struct_name_tok.line, struct_name_tok.column)
            return struct

        # if / elif / else  (0.18.0: three single keywords, no compound one)
        if tok.type == TOKEN_IDENT and tok.value in ("if", "elif"):
            t_if = self.consume(TOKEN_IDENT)
            condition = self.parse_expression()
            self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the condition line?")

            body = self.parse_block("the 'if' condition")

            save_pos = self.pos
            self.skip_newlines()

            else_body = []
            tok_next = self.peek()
            if tok_next and tok_next.type == TOKEN_IDENT and tok_next.value == "elif":
                # elif condition:  ≡  a nested 'if' that is the whole else body
                else_body = [self._parse_statement()]
            elif tok_next and tok_next.type == TOKEN_IDENT and tok_next.value == "else":
                self.consume(TOKEN_IDENT)
                self.consume(TOKEN_PUNCT, ":", hint="the form is:  else:   or   elif condition:")
                else_body = self.parse_block("'else'")
            else:
                self.pos = save_pos

            return IfNode(condition, body, else_body, line=t_if.line, column=t_if.column)

        # جملة حالات
        if tok.type == TOKEN_IDENT and tok.value == "match":
            t_switch = self.consume(TOKEN_IDENT, "match")
            expr = self.parse_expression()
            self.consume(TOKEN_PUNCT, ":", hint="the form is:  match expression:")

            self.skip_newlines()

            cases = []
            if self.peek() and self.peek().type == TOKEN_INDENT:
                self.consume(TOKEN_INDENT)
                while self.peek() and self.peek().type != TOKEN_DEDENT:
                    if self.peek().type == TOKEN_NEWLINE:
                        self.pos += 1
                        continue

                    if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "case":
                        t_case = self.consume(TOKEN_IDENT, "case")
                        patterns = []
                        is_default = False

                        if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "_":
                            self.consume(TOKEN_IDENT, "_")
                            is_default = True
                        else:
                            while True:
                                # نمط تعداد موسوم: اسم_تعداد.اسم_عضو(ربط1, ربط2)، ومؤهَّلاً: وحدة.تعداد.عضو(ربط) (0.20.3)
                                names = self.tagged_pattern_names()
                                if names:
                                    patterns.append(self.parse_tagged_pattern(names))
                                else:
                                    pat_expr = self.parse_logical_and()
                                    patterns.append(pat_expr)
                                if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "or":
                                    self.consume(TOKEN_IDENT, "or")
                                else:
                                    break

                        self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the case's line?")

                        case_body = self.parse_block("the case")

                        cases.append(CaseNode(patterns, case_body, is_default=is_default, line=t_case.line, column=t_case.column))
                    else:
                        raise self.error(
                            f"expected 'case' inside a 'match' block but found {self.describe(self.peek())}",
                            self.peek(),
                            hint="every branch inside 'match' starts with:  case value:  and the default branch:  case _:",
                        )

                if self.peek() and self.peek().type == TOKEN_DEDENT:
                    self.consume(TOKEN_DEDENT)

            return SwitchNode(expr, cases, line=t_switch.line, column=t_switch.column)

        # 0.20.0: for و while حُذفتا. تشخيص مهاجر لمن يكتب الصيغة القديمة (وهما اسمان عاديان في غير رأس حلقة)
        if tok.type == TOKEN_IDENT and tok.value in ("for", "while") and self.looks_like_old_loop(tok.value):
            raise self.error(
                f"'{tok.value}' was removed in 0.20.0: the only loop is 'loop'",
                tok,
                hint=("loop item in items:   loop condition:   loop:  (a loop with no end). "
                      "scripts/migrate_0_20.py converts a program written for 0.19."),
            )

        # الحلقة الوحيدة (0.20.0، البند 2): loop:  و loop شرط:  و loop عنصر in عناصر:
        if tok.type == TOKEN_IDENT and tok.value == "loop":
            loop_hint = ("the three forms are:  loop item in items:   loop condition:   loop:  "
                         "(a loop with no end)")
            t_loop = self.consume(TOKEN_IDENT, "loop")

            # loop:  — بلا نهاية (تكافئ شرطاً صادقاً دائماً)
            if self.is_punct(":"):
                self.consume(TOKEN_PUNCT, ":")
                body = self.parse_block("the 'loop'")
                condition = BoolNode(True, line=t_loop.line, column=t_loop.column)
                return WhileNode(condition, body, line=t_loop.line, column=t_loop.column)

            # loop عنصر in عناصر:  — تُفرَّق عن الشرط بوجود 'in' في المستوى الأعلى قبل ':'
            if self.loop_has_in():
                unpack, value_tok = None, None
                if self.is_op("("):
                    # loop (س, ص) in مواضع: (0.14.0) العنصر صف يُفكّ في أول الجسم
                    self.consume(TOKEN_OP, "(")
                    unpack = self.destructure_targets("a name in the loop item's destructuring")
                    self.consume(TOKEN_OP, ")", hint="the form is:  loop (x, y) in items:")
                    hidden = f"·item{t_loop.line}_{t_loop.column}"   # «·» لا تكتبه يد: لا يصطدم باسم في البرنامج
                    item_tok = Token(TOKEN_IDENT, hidden, line=t_loop.line, column=t_loop.column)
                else:
                    item_tok = self.binding(self.name(what="a variable name after 'loop'", hint=loop_hint))
                    if self.is_punct(","):          # loop k, v in m: (0.24.0) المفتاح وقيمته
                        self.consume(TOKEN_PUNCT, ",")
                        value_tok = self.binding(self.name(what="a name for the value after ','", hint="the form is:  loop key, value in map:"))
                self.consume(TOKEN_IDENT, "in", hint=loop_hint)
                iterable_expr = self.parse_expression()
                self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the loop's line?")

                body = self.parse_block("the 'loop'")
                if unpack is not None:
                    body = [DestructureNode(unpack, VarNode(item_tok.value, line=t_loop.line, column=t_loop.column),
                                            line=t_loop.line, column=t_loop.column)] + body
                return ForInNode(item_tok.value, iterable_expr, body, line=t_loop.line, column=t_loop.column,
                                 value_name=value_tok.value if value_tok else None, value_site=(value_tok.line, value_tok.column) if value_tok else None)

            # loop شرط:
            condition = self.parse_expression()
            self.consume(TOKEN_PUNCT, ":", hint="did you forget the ':' at the end of the loop's line?")
            body = self.parse_block("the 'loop'")
            return WhileNode(condition, body, line=t_loop.line, column=t_loop.column)

        # تفكيك صف (0.14.0): خ, ب = قسم(7, 2)
        if self.starts_destructure():
            return self.parse_destructure()
        # متغير بنوع صف (0.14.0): ن (خارج عدد64, باقي عدد64) = (3, 1). «اسم (اسم نوع» لا يكون استدعاءً: الوسيطان بلا فاصلة
        if self.starts_tuple_declaration():
            name_tok = self.binding(self.name())
            declared = self.parse_type(f"the type of the variable '{name_tok.value}'")
            self.consume(TOKEN_PUNCT, "=", hint=f"the form is:  {name_tok.value} {declared} = value")
            return AssignNode(name_tok.value, self.parse_value(), expected_type=declared,
                              line=name_tok.line, column=name_tok.column)

        if self.at_try():
            return self.parse_value()

        # التعيينات والتعبير المباشر
        expr = self.parse_expression()

        # تعريف بنوع صريح:  الاسم النوع = القيمة   (النوع قد يكون قائمة[عدد] ونحوه)
        if isinstance(expr, VarNode) and self.is_op("!"):
            # الاسم !ن = قيمة: يُقرأ تعريفاً بنوع كي يقول المحلل الدلالي إن !ن نوع إرجاع فقط
            declared = self.parse_type(f"the type of the variable '{expr.name}'")
            self.consume(TOKEN_PUNCT, "=", hint=f"the form is:  {expr.name} {declared} = value")
            val_expr = self.parse_value()
            return AssignNode(expr.name, val_expr, expected_type=declared, line=expr.line, column=expr.column)
        if isinstance(expr, VarNode) and self.peek() and self.peek().type == TOKEN_IDENT:
            after = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            fn_type = self.peek().value == "func" and after is not None and after.type == TOKEN_OP and after.value == "("
            ends = after is None or after.type in (TOKEN_NEWLINE, TOKEN_DEDENT)
            alone = ends and (self.peek().value in ARABIC_TYPES or self.peek().value in TYPE_ALIASES)      # x i64  بلا قيمة
            if fn_type or alone or (after is not None and after.type == TOKEN_PUNCT and after.value in ("=", "[", ".", OPTIONAL_MARK)):
                declared = self.parse_type(f"the type of the variable '{expr.name}'")
                if self.peek() is None or self.peek().type in (TOKEN_NEWLINE, TOKEN_DEDENT):
                    # بلا قيمة (0.24.0): مصفوفة أعداد تبدأ بأصفار، وغيرها يقول المحلل كيف تُكتب قيمته
                    return AssignNode(expr.name, ZeroNode(line=expr.line, column=expr.column), expected_type=declared, line=expr.line, column=expr.column)
                self.consume(TOKEN_PUNCT, "=", hint=f"the form is:  {expr.name} {declared} = value")
                val_expr = self.parse_value()
                return AssignNode(expr.name, val_expr, expected_type=declared, line=expr.line, column=expr.column)

        if self.peek() and self.peek().type == TOKEN_PUNCT and self.peek().value in ASSIGN_OPERATORS:
            op_tok = self.consume(TOKEN_PUNCT)
            val_expr = self.parse_value()
            if isinstance(expr, (VarNode, GetFieldNode, IndexNode, FuncCallNode)):
                # الاستدعاء موضعٌ فقط إن كان محتوى(مؤشر)؛ يتحقق منه المحلل الدلالي
                return AugAssignNode(expr, op_tok.value[0], val_expr, line=op_tok.line, column=op_tok.column)
            raise self.error(
                f"the left side of '{op_tok.value}' cannot be modified",
                op_tok,
                hint="you can modify a variable, an item by index a[i], a struct's field value.field, or deref(pointer).",
            )

        if self.peek() and self.peek().type == TOKEN_PUNCT and self.peek().value == "=":
            eq_tok = self.consume(TOKEN_PUNCT, "=")
            val_expr = self.parse_value()

            if isinstance(expr, VarNode):
                return AssignNode(expr.name, val_expr, line=expr.line, column=expr.column)
            elif isinstance(expr, GetFieldNode):
                return SetFieldNode(expr.obj_expr, expr.field_name, val_expr, line=expr.line, column=expr.column)
            elif isinstance(expr, IndexNode):
                node = IndexAssignNode(expr.var_name, expr.index_expr, val_expr, line=expr.line, column=expr.column)
                if isinstance(val_expr, ListNode) and isinstance(expr.var_name, str):
                    # اسم[ف] = [..] تحتمل أيضاً الصيغة القديمة لتعريف مصفوفة (م[3] = [1, 2, 3]).
                    # الفصل بينهما يحتاج معرفة هل الاسم حاوية معرّفة، فنترك القرار للمراحل التالية
                    # (lang_types.index_assign_is_array_form) ونرفق القراءة الأخرى هنا.
                    node.array_form = AssignNode(
                        expr.var_name,
                        ArrayNode(val_expr.elements, capacity=expr.index_expr, line=val_expr.line, column=val_expr.column),
                        line=expr.line, column=expr.column,
                    )
                return node
            elif isinstance(expr, FuncCallNode):
                # محتوى(مؤشر) = قيمة؛ أي استدعاء آخر يرفضه المحلل الدلالي برسالة أوضح
                return DerefAssignNode(expr, val_expr, line=expr.line, column=expr.column)

            if isinstance(expr, ListPartNode):
                raise self.error("a part of a list is for reading, and cannot be assigned to", eq_tok, hint="go over the places with a loop:  loop i in range(a, b):  and write  q[i] = ...")
            raise self.error(
                "the left side of '=' cannot be assigned to",
                eq_tok,
                hint="you can assign to a variable, to an item by index a[i], to a struct's field value.field, or to deref(pointer).",
            )

        return expr

    # ------------------------------------------------------------- التعابير

    def too_complex(self, tok):
        return self.error(
            f"the expression is deeper than the compiler supports (more than {MAX_EXPRESSION_DEPTH} levels of brackets or chained operations)",
            tok,
            hint="split the expression across several statements using intermediate variables.",
        )

    def binary(self, left, op_tok, right):
        """عقدة عملية ثنائية مع تتبّع عمق الشجرة (سلسلة 1 + 1 + ... تبني شجرة بعمق طولها)."""
        node = BinaryOpNode(left, op_tok.value, right, line=op_tok.line, column=op_tok.column)
        node.depth = 1 + max(getattr(left, "depth", 0), getattr(right, "depth", 0))
        if node.depth > MAX_EXPRESSION_DEPTH:
            raise self.too_complex(op_tok)
        return node

    def parse_expression(self):
        self.expression_depth += 1
        try:
            if self.expression_depth > MAX_EXPRESSION_DEPTH:
                raise self.too_complex(self.peek())
            expr = self.parse_logical_or()
            if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value in ("from", "with"):
                expr = self.parse_error_context(expr)
            return expr
        finally:
            self.expression_depth -= 1

    def parse_error_context(self, expr):
        """قيمة خطأ بسياق (0.11.0):  خطأ.اسم بسبب خ مع قيمة, قيمة  (بسبب أولاً إن اجتمعتا)."""
        start = self.peek()
        if not self.legacy:
            raise self.error(f"'{start.value}' after an error was removed in 0.23.0: an error is a name and one text", start,
                             hint='write the text between brackets:  return error.BadLine("line " + str(n) + ": " + message(err))')
        cause, values = None, []
        if self.peek().value == "from":
            self.consume(TOKEN_IDENT, "from")
            cause = self.parse_logical_or()
        if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "with":
            self.consume(TOKEN_IDENT, "with")
            values.append(self.parse_logical_or())
            while self.is_punct(","):
                self.consume(TOKEN_PUNCT, ",")
                values.append(self.parse_logical_or())
        if self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "from":
            raise self.error("'from' comes before 'with': error.name from e with values", self.peek(),
                             hint="the form is:  return error.name from e with \"detail\", value")
        return ErrorContextNode(expr, cause, values, line=start.line, column=start.column)

    def parse_logical_or(self):
        left = self.parse_logical_and()
        while self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "or":
            op_tok = self.consume(TOKEN_IDENT)
            right = self.parse_logical_and()
            left = self.binary(left, op_tok, right)
        return left

    def parse_logical_and(self):
        left = self.parse_not()
        while self.peek() and self.peek().type == TOKEN_IDENT and self.peek().value == "and":
            op_tok = self.consume(TOKEN_IDENT)
            right = self.parse_not()
            left = self.binary(left, op_tok, right)
        return left

    def parse_not(self):
        """not x (0.22.0): تحت المقارنة وفوق and، فـ not a == b هي not (a == b)."""
        tok = self.peek()
        if not (tok and tok.type == TOKEN_IDENT and tok.value == "not"):
            return self.parse_comparison()
        self.consume(TOKEN_IDENT)
        self.expression_depth += 1
        try:
            if self.expression_depth > MAX_EXPRESSION_DEPTH:
                raise self.too_complex(tok)
            right = self.parse_not()
        finally:
            self.expression_depth -= 1
        node = UnaryOpNode("not", right, line=tok.line, column=tok.column)
        node.depth = 1 + getattr(right, "depth", 0)
        return node

    def parse_comparison(self):
        left = self.parse_bit_or()
        while self.peek() and self.peek().type == TOKEN_OP and self.peek().value in (">", "<", ">=", "<=", "==", "!="):
            op_tok = self.consume(TOKEN_OP)
            right = self.parse_bit_or()
            left = self.binary(left, op_tok, right)
        return left

    # عمليات البتات بين المقارنة والجمع، بأسبقية بايثون: | ثم ^ ثم & ثم الإزاحة (القرار 6)
    def _binary_level(self, operators, next_level):
        left = next_level()
        while self.peek() and self.peek().type == TOKEN_OP and self.peek().value in operators:
            op_tok = self.consume(TOKEN_OP)
            right = next_level()
            left = self.binary(left, op_tok, right)
        return left

    def parse_bit_or(self):
        return self._binary_level(("|",), self.parse_bit_xor)

    def parse_bit_xor(self):
        return self._binary_level(("^",), self.parse_bit_and)

    def parse_bit_and(self):
        return self._binary_level(("&",), self.parse_shift)

    def parse_shift(self):
        return self._binary_level(("<<", ">>"), self.parse_add_sub)

    def parse_add_sub(self):
        left = self.parse_mul_div()
        while self.peek() and self.peek().type == TOKEN_OP and self.peek().value in ("+", "-"):
            op_tok = self.consume(TOKEN_OP)
            right = self.parse_mul_div()
            left = self.binary(left, op_tok, right)
        return left

    def parse_mul_div(self):
        left = self.parse_unary()
        while self.peek() and self.peek().type == TOKEN_OP and self.peek().value in ("*", "/", "%"):
            op_tok = self.consume(TOKEN_OP)
            right = self.parse_unary()
            left = self.binary(left, op_tok, right)
        return left

    def parse_unary(self):
        tok = self.peek()
        if tok and tok.type == TOKEN_IDENT and tok.value == "unchecked":
            nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
            if nxt is not None and nxt.type == TOKEN_IDENT:
                t_unchecked = self.consume(TOKEN_IDENT, "unchecked")
                return UncheckedNode(self.parse_unary(), line=t_unchecked.line, column=t_unchecked.column)
        if tok and tok.type == TOKEN_OP and tok.value == "&":
            # 0.20.0 (البند 5): «&مكان» وسيطاً لمعامل كُتب «&النوع»
            amp = self.consume(TOKEN_OP, "&")
            self.expression_depth += 1
            try:
                if self.expression_depth > MAX_EXPRESSION_DEPTH:
                    raise self.too_complex(amp)
                place = self.parse_unary()
            finally:
                self.expression_depth -= 1
            node = RefNode(place, line=amp.line, column=amp.column)
            node.depth = 1 + getattr(place, "depth", 0)
            return node
        if tok and tok.type == TOKEN_IDENT and tok.value == "not":
            raise self.error("'not' after an operator needs brackets", tok, hint="write  (not x)  as one value.")
        if tok and tok.type == TOKEN_OP and tok.value == "!":
            raise self.error("'!' became 'not' in 0.22", tok, hint="write  not x  . (and '!=' stays)")
        if tok and tok.type == TOKEN_OP and tok.value in ("-", "~"):
            op_tok = self.consume(TOKEN_OP)
            self.expression_depth += 1
            try:
                if self.expression_depth > MAX_EXPRESSION_DEPTH:
                    raise self.too_complex(op_tok)
                right = self.parse_unary()
            finally:
                self.expression_depth -= 1
            node = UnaryOpNode(op_tok.value, right, line=op_tok.line, column=op_tok.column)
            node.depth = 1 + getattr(right, "depth", 0)
            return node
        return self.parse_primary()

    def starts_tuple_declaration(self):
        """
        «n (i64, str) = ...» أو «n (count i64, name str) = ...»: اسم ثم قوس يُغلق ويليه «=». والنداء n(...) لا تليه «=».
        """
        after = self.peek(1)
        if self.peek().type != TOKEN_IDENT or BUILTINS.get(self.peek().value) is not None \
                or after is None or after.type != TOKEN_OP or after.value != "(":
            return False                # deref(p) = 5، وq[0] = 5
        depth = 0
        for at in range(self.pos + 1, len(self.tokens)):
            tok = self.tokens[at]
            if tok.type == TOKEN_NEWLINE:
                return False
            if tok.value in ("(", "[") and tok.type in (TOKEN_OP, TOKEN_PUNCT):
                depth += 1
            elif tok.value in (")", "]") and tok.type in (TOKEN_OP, TOKEN_PUNCT):
                depth -= 1
                if depth == 0:
                    rest = self.tokens[at + 1:at + 3]
                    if rest and rest[0].type == TOKEN_PUNCT and rest[0].value == OPTIONAL_MARK:
                        rest = rest[1:]         # n (i64, str)? = nil
                    return bool(rest) and rest[0].type == TOKEN_PUNCT and rest[0].value == "="
            elif at == self.pos + 1:
                return False
        return False

    def starts_destructure(self):
        """اسم (أو _) ثم فاصلة ثم أسماء حتى «=»: تفكيك صف. و«_ =» وحدها إهمال صريح (0.19.0)."""
        first, second = self.peek(), self.peek(1)
        if (first is not None and first.type == TOKEN_IDENT and first.value == "_"
                and second is not None and second.type == TOKEN_PUNCT and second.value == "="):
            return True
        i = self.pos
        count = 0
        while i < len(self.tokens):
            tok = self.tokens[i]
            if tok.type != TOKEN_IDENT:
                return False
            count += 1
            nxt = self.tokens[i + 1] if i + 1 < len(self.tokens) else None
            if nxt is None or nxt.type != TOKEN_PUNCT:
                return False
            if nxt.value == "=":
                return count >= 2
            if nxt.value != ",":
                return False
            i += 2
        return False

    def destructure_targets(self, what):
        targets = []
        while True:
            tok = self.peek()
            if tok is not None and tok.type == TOKEN_IDENT and tok.value == "_":
                self.consume(TOKEN_IDENT, "_")
                targets.append(("_", tok.line, tok.column))
            else:
                tok = self.binding(self.name(what=what))
                targets.append((tok.value, tok.line, tok.column))
            if not self.is_punct(","):
                return targets
            self.consume(TOKEN_PUNCT, ",")

    def parse_destructure(self):
        first = self.peek()
        targets = self.destructure_targets("a name in the tuple destructuring")
        self.consume(TOKEN_PUNCT, "=", hint="the form is:  q, r = divide(7, 2)")
        value = self.parse_value()
        return DestructureNode(targets, value, line=first.line, column=first.column)

    def parse_call_argument(self, call_name, position):
        """
        وسيط استدعاء. في موضع نوع لمدمجة تأخذ نوعاً (حجم_النوع، احجز، حوّل...) اسمٌ يتبعه «[» نوع مركّب يُقرأ نوعاً
        (0.14.0): مصفوفة[كسر64, 3] فيها فاصلة لا تقبلها الفهرسة. والاسم المفرد يبقى تعبيراً كما كان.
        """
        builtin = BUILTINS.get(call_name)
        nxt = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if (builtin is not None and position in getattr(builtin, "type_args", ()) and self.peek().type == TOKEN_IDENT
                and self.peek().value == "void"):
            raise self.void_error(self.peek())
        if (builtin is not None and position in getattr(builtin, "type_args", ()) and self.peek().type == TOKEN_IDENT
                and nxt is not None and nxt.type == TOKEN_PUNCT and nxt.value == "["):
            start = self.peek()
            return TypeArgNode(self.parse_type("the argument's type"), line=start.line, column=start.column)
        return self.parse_expression()

    def parse_call(self, name_tok):
        """وسائط استدعاء بعد اسمه: ( تعبير, تعبير, حقل = تعبير ... )"""
        call_name = name_tok.value
        self.consume(TOKEN_OP, "(")
        args = []
        arg_names = []
        arg_name_positions = []
        if self.is_punct(","):
            raise self.extra_comma_error(self.peek(), call_name)
        if not self.is_op(")"):
            while True:
                # اسم = قيمة: إنشاء هيكل بأسماء حقوله
                after = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
                if (self.peek().type == TOKEN_IDENT and after is not None
                        and after.type == TOKEN_PUNCT and after.value == "="):
                    arg_tok = self.consume(TOKEN_IDENT)
                    arg_names.append(arg_tok.value)
                    arg_name_positions.append((arg_tok.line, arg_tok.column))
                    self.consume(TOKEN_PUNCT, "=")
                else:
                    arg_names.append(None)
                    arg_name_positions.append(None)
                args.append(self.parse_call_argument(call_name, len(args)))
                if self.is_punct(","):
                    comma_tok = self.consume(TOKEN_PUNCT, ",")
                    if self.is_op(")") or self.is_punct(","):
                        raise self.extra_comma_error(comma_tok, call_name)
                else:
                    break
        self.consume(TOKEN_OP, ")", hint=f"did you forget to close the call bracket of '{call_name}', or a comma ',' between the arguments?")
        return FuncCallNode(call_name, args, line=name_tok.line, column=name_tok.column,
                                 arg_names=arg_names, arg_name_positions=arg_name_positions)

    def parse_dynamic(self, tok):
        """dynlist(1, 2)، وdynmap("a": 1)، وبنوعها: dynlist[str]()، وdynmap[str, i64]()."""
        name, mapping = tok.value, tok.value == "dynmap"
        form = 'the form is:  dynmap("a": 1)   or   dynmap[str, i64]()' if mapping else "the form is:  dynlist(1, 2)   or   dynlist[str]()"
        self.consume(TOKEN_IDENT)
        types, keys, values = [], [], []
        if self.is_punct("["):
            self.consume(TOKEN_PUNCT, "[")
            types.append(self.parse_type(f"the item type of '{name}'"))
            if mapping:
                self.consume(TOKEN_PUNCT, ",", hint=form)
                types.append(self.parse_type(f"the value type of '{name}'"))
            self.consume(TOKEN_PUNCT, "]", hint=form)
        self.consume(TOKEN_OP, "(", hint=form)
        while not self.is_op(")"):
            first = self.parse_expression()
            if mapping:
                self.consume(TOKEN_PUNCT, ":", hint=form)
                keys.append(first)
                first = self.parse_expression()
            values.append(first)
            if not self.is_punct(","):
                break
            self.consume(TOKEN_PUNCT, ",")
        self.consume(TOKEN_OP, ")", hint=form)
        if mapping:
            return DictNode(keys, values, line=tok.line, column=tok.column, dynamic=True, types=types)
        return ListNode(values, line=tok.line, column=tok.column, dynamic=True, types=types)

    def parse_primary(self):
        tok = self.peek()
        if not tok:
            raise self.error("the file ended before the expression was complete: expected a value or an expression")

        base_node = None

        after = self.tokens[self.pos + 1] if self.pos + 1 < len(self.tokens) else None
        if tok.type == TOKEN_IDENT and tok.value == "error" and after is not None and after.type == TOKEN_PUNCT \
                and after.value == ".":
            t_err = self.consume(TOKEN_IDENT, "error")
            self.consume(TOKEN_PUNCT, ".")
            name_tok = self.consume(TOKEN_IDENT, what="an error name after 'error.'", hint="for example: error.NotFound")
            text = None
            if self.is_op("("):
                t_open = self.consume(TOKEN_OP, "(")
                shape = f'the form is:  error.{name_tok.value}   or   error.{name_tok.value}("the text")'
                if self.is_op(")"):
                    raise self.error("the brackets after an error's name hold its text", t_open, hint=shape)
                text = self.parse_expression()
                if self.is_punct(","):
                    raise self.error("an error takes one text", self.peek(), hint=shape + '. join the pieces with +:  "line " + str(n)')
                self.consume(TOKEN_OP, ")", hint=shape)
            return ErrorValueNode(name_tok.value, line=t_err.line, column=t_err.column, text=text)

        if tok.type == TOKEN_IDENT and tok.value == "try" and after is not None and not (after.type == TOKEN_PUNCT and after.value in ("=", ",")):
            raise self.error("'try' is only written at the start of a line, or right after '=' or 'return'", tok, hint=self.TRY_HINT)

        if tok.type == TOKEN_IDENT and tok.value in ("dynlist", "dynmap") and after is not None and after.value in ("(", "["):
            base_node = self.parse_dynamic(tok)

        elif tok.type == TOKEN_PUNCT and tok.value == "[":
            start_tok = self.consume(TOKEN_PUNCT, "[")
            elements = []
            if not self.is_punct("]"):
                while True:
                    elements.append(self.parse_expression())
                    if self.is_punct(","):
                        self.consume(TOKEN_PUNCT, ",")
                        if self.is_punct("]"):
                            break           # فاصلة أخيرة قبل الإغلاق: قائمة على أسطر (منذ 0.11.0)
                    else:
                        break
            self.consume(TOKEN_PUNCT, "]", hint="did you forget to close the list with ']', or a comma ',' between the items?")
            base_node = ListNode(elements, line=start_tok.line, column=start_tok.column)

        elif tok.type == TOKEN_PUNCT and tok.value == "{":
            start_tok = self.consume(TOKEN_PUNCT, "{")
            keys = []
            values = []
            if not self.is_punct("}"):
                while True:
                    k_expr = self.parse_expression()
                    self.consume(TOKEN_PUNCT, ":", hint="the form is:  {key: value, key: value}")
                    v_expr = self.parse_expression()
                    keys.append(k_expr)
                    values.append(v_expr)
                    if self.is_punct(","):
                        self.consume(TOKEN_PUNCT, ",")
                        if self.is_punct("}"):
                            break           # فاصلة أخيرة قبل الإغلاق: قاموس على أسطر (منذ 0.11.0)
                    else:
                        break
            self.consume(TOKEN_PUNCT, "}", hint="did you forget to close the map with '}', or a comma ',' between the items?")
            base_node = DictNode(keys, values, line=start_tok.line, column=start_tok.column)

        elif tok.type == TOKEN_STRING:
            str_tok = self.consume(TOKEN_STRING)
            base_node = StringNode(str_tok.value, line=str_tok.line, column=str_tok.column)

        elif tok.type == TOKEN_CHAR:
            char_tok = self.consume(TOKEN_CHAR)
            base_node = CharNode(char_tok.value, line=char_tok.line, column=char_tok.column)

        elif tok.type == TOKEN_NUMBER:
            num_tok = self.consume(TOKEN_NUMBER)
            base_node = NumberNode(num_tok.value, line=num_tok.line, column=num_tok.column)

        elif tok.type == TOKEN_FLOAT:
            flt_tok = self.consume(TOKEN_FLOAT)
            base_node = FloatNode(flt_tok.value, line=flt_tok.line, column=flt_tok.column)

        elif tok.type == TOKEN_BOOL:
            bool_tok = self.consume(TOKEN_BOOL)
            base_node = BoolNode(bool_tok.value, line=bool_tok.line, column=bool_tok.column)

        elif tok.type == TOKEN_NONE:
            none_tok = self.consume(TOKEN_NONE)
            base_node = NoneNode(line=none_tok.line, column=none_tok.column)

        elif tok.type == TOKEN_IDENT:
            id_tok = self.check_name(self.consume(TOKEN_IDENT))
            ident_name = id_tok.value
            if is_keyword_builtin(ident_name) and not self.is_op("("):
                nxt = self.peek()
                if nxt is not None and nxt.type == TOKEN_PUNCT and (nxt.value == "=" or nxt.value in ASSIGN_OPERATORS):
                    self.binding(id_tok)          # طول = 3: اسم متغير
                self.consume(TOKEN_OP, "(", hint=f"the form is: {BUILTINS[ident_name].usage}")
            if self.is_op("("):
                base_node = self.parse_call(id_tok)
            else:
                base_node = VarNode(ident_name, line=id_tok.line, column=id_tok.column)

        elif tok.type == TOKEN_OP and tok.value == "(":
            open_tok = self.consume(TOKEN_OP, "(")
            expr = self.parse_expression()
            if self.is_punct(","):
                # قيمة صف (0.14.0): (ا / ب, ا % ب)؛ نوعها من السياق
                elements = [expr]
                while self.is_punct(","):
                    self.consume(TOKEN_PUNCT, ",")
                    elements.append(self.parse_expression())
                self.consume(TOKEN_OP, ")", hint="did you forget to close the tuple's bracket?")
                base_node = TupleNode(elements, line=open_tok.line, column=open_tok.column)
            else:
                self.consume(TOKEN_OP, ")", hint="did you forget to close the bracket?")
                base_node = expr

        elif tok.type in (TOKEN_NEWLINE, TOKEN_DEDENT, TOKEN_INDENT):
            raise self.error(
                f"an incomplete expression: expected a value but found {self.describe(tok)}",
                tok,
                hint="complete the expression with a value or a variable (after '=' or '+', say).",
            )
        else:
            raise self.error(
                f"a token that is not valid in this place: {self.describe(tok)}",
                tok,
                hint="check the order of the operations and that the brackets balance.",
            )

        node = base_node
        while self.peek():
            if self.peek().type == TOKEN_PUNCT and self.peek().value == ".":
                dot_tok = self.consume(TOKEN_PUNCT, ".")
                field_tok = self.consume(TOKEN_IDENT, what="a field name after '.'")
                if isinstance(node, VarNode) and self.is_op("("):
                    # وحدة.دالة(...): استدعاء مؤهَّل (محمِّل الوحدات يتحقق أن الاسم وحدة مستوردة)
                    call = self.parse_call(field_tok)
                    call.qualifier, call.qualifier_column = node.name, node.column
                    node = call
                    continue
                node = GetFieldNode(node, field_tok.value, line=dot_tok.line, column=dot_tok.column)
            elif self.peek().type == TOKEN_PUNCT and self.peek().value == "[":
                bracket_tok = self.consume(TOKEN_PUNCT, "[")
                generic = self.try_generic_args(node, bracket_tok)
                if generic is not None:
                    node = generic
                    continue
                idx_expr = None if self.is_punct(":") else self.parse_expression()
                if self.is_punct(":"):              # q[a:b] وq[a:] وq[:b] (0.24.0)
                    self.consume(TOKEN_PUNCT, ":")
                    stop = None if self.is_punct("]") else self.parse_expression()
                    self.consume(TOKEN_PUNCT, "]", hint="the form is:  q[a:b]   or   q[a:]   or   q[:b]")
                    node = ListPartNode(node, idx_expr, stop, line=bracket_tok.line, column=bracket_tok.column)
                    continue
                self.consume(TOKEN_PUNCT, "]", hint="did you forget to close the index with ']'?")
                if isinstance(node, VarNode):
                    node = IndexNode(node.name, idx_expr, line=bracket_tok.line, column=bracket_tok.column)
                else:
                    node = IndexNode(node, idx_expr, line=bracket_tok.line, column=bracket_tok.column)
            elif self.is_op("(") and not isinstance(node, VarNode):
                # استدعاء قيمة من نوع داله(...): ق[0](س)، ع.ف(س)، صانع()(س)
                paren = self.peek()
                call = self.parse_call(Token(TOKEN_IDENT, "the function", paren.line, paren.column))
                named = next((p for n, p in zip(call.arg_names, call.arg_name_positions) if n is not None), None)
                if named is not None:
                    raise self.error("named values (name = value) are only for building structs, not for calling a function pointer",
                                     Token(TOKEN_IDENT, "", named[0], named[1]),
                                     hint="pass the arguments in order.")
                node = CallExprNode(node, call.args, line=paren.line, column=paren.column)
            else:
                break
        return node

def surviving_statements(code, error):
    """
    الجمل السليمة من ملف فشل تحليله (0.20.3)، للأدوات وحدها: ما بعد الخطأ النحوي سلم في parse_program، وبعد خطأ لفظي
    (لا رموز أصلاً) يُحلَّل ما قبل سطره؛ والاستيراد في أول الملف.
    """
    found = getattr(error, "statements", None)
    if found is not None:
        return found
    line = getattr(error, "line", 0) or (error.errors[0].line if getattr(error, "errors", None) else 0)
    before = "\n".join(code.split("\n")[:max(0, line - 1)]) + "\n"
    try:
        return parse_code(before)
    except CompilationFailed as e:
        return getattr(e, "statements", [])
    except CompilerError:
        return []


def parse_code(code: str):
    code = code.lstrip("﻿")
    tokens = tokenize(code)
    parser = Parser(tokens, code)
    return parser.parse_program()