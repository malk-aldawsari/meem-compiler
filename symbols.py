# my_compiler/symbols.py
"""
‎--symbols file.me --json (0.20.3، عقد الأدوات 4): كل اسم في الملف: تعريفه واستعمالاته ونوعه، بالسطر والعمود.

مرحلتان مستقلتان، فالنتيجة نافعة ولو كان في الملف خطأ:
  1. المواضع: مرور ساكن على الشجرة كما كُتبت (قبل أن يبدّل محمِّل الوحدات الأسماء) بقواعد النطاق نفسها: المعاملات
     والمتغيرات نطاقها الدالة، وروابط «case شكل.دائرة(نق)» نطاقها الحالة، وما بعدها المستوى الأعلى ثم المستورد ثم المدمجات.
  2. الأنواع: من المحلل الدلالي، بكل ما حلّله قبل أن يتوقف. ومنها يُعرف هيكل الحقل في «ع.س».

كل موضع يُثبَّت على رمز بهذا الاسم في السطر نفسه (Index.site)، فلا يُطبع موضع لا اسم فيه.
"""

import os

from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, GetFieldNode, SetFieldNode, FuncCallNode, CallExprNode, IndexNode, IndexAssignNode,
    AssignNode, ConstAssignNode, AugAssignNode, DestructureNode, ForInNode, SwitchNode, TaggedUnionPatternNode, RefNode,
    FuncDefNode, ExternFuncNode, StructDefNode, EnumDefNode, ErrorSetNode, ErrorValueNode, TypeArgNode, GenericArgsNode,
    DerefAssignNode,
)
from .builtin_funcs import BUILTINS
from .builtin_signatures import SIGNATURES, parse_signature
from .diagnostics import CompilationFailed, CompilerError
from .lang_types import ARABIC_TYPES, STANDARD_ERRORS, TYPE_ALIASES, UNKNOWN, type_to_source
from .lexer import tokenize
from .modules import load_program, doc_comment, signature_text, type_text
from .parser import parse_code, surviving_statements
from .symbol_table import SymbolTable
from .tokens import TOKEN_IDENT

SYMBOLS_VERSION = 1


class Entry:
    """اسم واحد له تعريف (إلا المدمج والخطأ القياسي) واستعمالات."""

    def __init__(self, name, kind, module, line, column, type_=None, container=None, signature=None, doc=()):
        self.name, self.kind, self.module = name, kind, module
        self.line, self.column = line, column
        self.type, self.container, self.signature = type_, container, signature
        self.doc = list(doc)
        self.references = []
        self.members = {}               # حقول الهيكل، أو أعضاء التعداد، أو حقول حمولة العضو
        self.length = len(name)         # طول ما يُعلَّم عند التعريف
        self.owner = None               # للمتغير: سطر دالته، ليُسأل المحلل عن نوعه
        self.texpr = None               # نوعه المكتوب شجرةً، ليُعرف هيكل حقله حين لا يعرفه المحلل
        self.pub = None                 # لتعريفات المستوى الأعلى: هل يراها من يستورد الملف؟
        self.internal = None            # للهيكل: اسمه الداخلي في المحلل


class Types:
    """ما عرفه المحلل الدلالي: أنواع المتغيرات، وهيكل كل حقل يُقرأ أو يُكتب."""

    def __init__(self):
        self.variables = {}             # (وحدة، سطر الدالة أو None، الاسم) -> [رموز]
        self.assigned = {}              # (وحدة، سطر، عمود، الاسم) -> {أنواع}
        self.field_owners = {}          # (وحدة، سطر، عمود النقطة) -> {اسم الهيكل الداخلي}

    def of_variable(self, entry):
        found = self.assigned.get((entry.module.key, entry.line, entry.column, entry.name)) or {
            s.type for s in self.variables.get((entry.module.key, entry.owner, entry.name), ())}
        found = {t for t in found if t is not None and t != UNKNOWN}
        return written_type(next(iter(found))) if len(found) == 1 else None

    def collect(self, module_key, root):
        """يقرأ التعليقات sem_* من شجرة حلّلها المحلل."""
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if isinstance(node, (list, tuple)):
                stack.extend(x for x in node if isinstance(x, (ASTNode, list, tuple)))
                continue
            if not isinstance(node, ASTNode) or id(node) in seen:
                continue
            seen.add(id(node))
            if isinstance(node, (GetFieldNode, SetFieldNode)):
                owner = struct_of(getattr(node.obj_expr, "sem_type", None))
                if owner is not None:
                    self.field_owners.setdefault((module_key, node.line, node.column), set()).add(owner)
            elif isinstance(node, AssignNode) and getattr(node, "sem_var_type", None) is not None:
                self.assigned.setdefault((module_key, node.line, node.column, node.var_name), set()).add(node.sem_var_type)
            for value in vars(node).values():
                if isinstance(value, (ASTNode, list, tuple)) and not isinstance(value, TypeExpr):
                    stack.append(value)


def written_type(t):
    """النوع بصيغة اللغة، أو None لما لا صيغة له."""
    text = type_to_source(t)
    return text if text and "·" not in text else None


def struct_of(t):
    while isinstance(t, tuple) and t and t[0] in ("ptr", "opt"):
        t = t[1]
    if isinstance(t, tuple) and t and t[0] == "struct":
        return t[1].split("[", 1)[0]
    return None


def analyze(program):
    """يشغّل المحلل الدلالي على كل دالة في الملف الرئيسي ويجمع ما عرفه. الأخطاء لا توقف الجمع. يرجع (الأنواع، سليم؟)."""
    from .semantic_analyzer import SemanticAnalyzer
    types = Types()
    analyzer = SemanticAnalyzer(program.main.code)
    analyzer.analyze_everything = True
    analyzer.library = not any(isinstance(n, FuncDefNode) and n.name == "main" for n in program.main.nodes)

    def on_define(name, symbol):
        module = analyzer.module.key if analyzer.module is not None else program.main.key
        func = analyzer.current_func["node"].line if analyzer.current_func else None
        types.variables.setdefault((module, func, name), []).append(symbol)

    SymbolTable.on_define = on_define
    try:
        errors, _warnings = analyzer.analyze_program(program)
        ok = not errors
    except (CompilationFailed, CompilerError, RecursionError):
        ok = False
    finally:
        SymbolTable.on_define = None
    for module in program.modules:
        types.collect(module.key, module.nodes)
        for node in module.nodes:
            if isinstance(node, FuncDefNode):
                types.collect(module.key, list(node.instances.values()))
    return types, ok


class Source:
    """ملف واحد: رموزه بأسطرها، وشجرته كما كُتبت، وأسماء مستواه الأعلى."""

    def __init__(self, module):
        self.module = module
        self.lines = module.code.splitlines()
        try:
            self.nodes = parse_code(module.code)
        except (CompilationFailed, CompilerError) as e:
            self.nodes = surviving_statements(module.code, e)
        self.tokens = {}
        code = module.code
        try:
            tokens = tokenize(code.lstrip("﻿"))
        except CompilerError as e:
            tokens = self.tokens_before(code, e.line)
        for tok in tokens:
            if tok.type == TOKEN_IDENT:
                self.tokens.setdefault((tok.line, tok.value), []).append(tok.column)
        self.globals = {}
        self.aliases = {}
        self.imports = []

    @staticmethod
    def tokens_before(code, line):
        try:
            return tokenize("\n".join(code.split("\n")[:max(0, line - 1)]) + "\n")
        except CompilerError:
            return []

    def site(self, name, line, column):
        """(سطر، عمود) أقرب رمز بهذا الاسم إلى الموضع في سطره، أو None."""
        columns = self.tokens.get((line, name))
        if not columns:
            return None
        return line, min(columns, key=lambda c: abs(c - column))


class Index:
    def __init__(self, program, types):
        self.program, self.types = program, types
        self.entries = []
        self.errors = {}                # (الوحدة، اسم الخطأ) -> رمزه: لكل ملف أخطاؤه (0.23.0)
        self.structs = {}               # الاسم الداخلي -> الهيكل
        self.sources = {}
        self.shared = {}                # المدمجات والأخطاء القياسية
        self.tuples = {}                # (min i64, max i64): صيغته -> حقوله؛ صفّان بالصيغة نفسها نوع واحد
        for module in program.modules:
            self.sources[module.key] = Source(module)
        for module in program.modules:
            self.declare_globals(self.sources[module.key])
        for module in program.modules:
            if not module.is_std or module is program.main:
                Walker(self, self.sources[module.key]).run()

    def add(self, entry):
        self.entries.append(entry)
        return entry

    def shared_entry(self, name, kind, signature=None):
        key = (kind, name)
        if key not in self.shared:
            self.shared[key] = self.add(Entry(name, kind, None, None, None, signature=signature))
        return self.shared[key]

    def error_entry(self, name, source):
        """خطأ كُتب error.name في ملف: منه، أو pub في ملف يستورده، أو قياسي."""
        if (source.module, name) in self.errors:
            return self.errors[source.module, name]
        for imported in source.imports:
            if imported.module.errors.get(name) and (imported.module, name) in self.errors:
                return self.errors[imported.module, name]
        return self.shared_entry(name, "error") if name in STANDARD_ERRORS else None

    # ------------------------------------------------------ تعريفات المستوى الأعلى

    def declare_globals(self, source):
        module = source.module
        for node, imported, alias in module.import_records:
            at = source.site(alias, node.line, node.column + len(source.lines[node.line - 1])) if node.line else None
            entry = self.add(Entry(alias, "module", module, at[0] if at else node.line, at[1] if at else node.column))
            if not at:                  # import "ادوات/شكل": الاسم داخل النص، فالتعريف كلمة import
                entry.length = len("import")
            source.aliases[alias] = (entry, self.sources.get(imported.key) if imported is not None else None)
            if imported is not None:
                source.imports.append(self.sources[imported.key])
        for node in source.nodes:
            self.declare(source, node, source.globals, None)
        # هيكل أو تعداد معرَّف داخل دالة يُرى في الملف كله، كما في المحلل
        for node in source.nodes:
            if isinstance(node, FuncDefNode):
                for nested in nested_types(node.body):
                    self.declare(source, nested, source.globals, node.name)

    def declare(self, source, node, table, container):
        """يعرّف دالة أو هيكلاً أو تعداداً أو ثابتاً أو أسماء أخطاء."""
        module = source.module
        doc = doc_comment(source.lines, node.line) if getattr(node, "line", 0) else []
        first = len(self.entries)
        try:
            self.declare_names(source, node, table, container, module, doc)
        finally:
            if container is None:                   # pub للتعريف وما فيه (حقوله وأعضاؤه وأسماء أخطائه)، 0.23.0
                for entry in self.entries[first:]:
                    entry.pub = bool(getattr(node, "pub", False))

    def declare_names(self, source, node, table, container, module, doc):
        if isinstance(node, (FuncDefNode, ExternFuncNode)):
            line, column = node.name_site
            kind = "function" if isinstance(node, FuncDefNode) else "extern"
            table[node.name] = self.add(Entry(node.name, kind, module, line, column, doc=doc, signature=signature_text(node),
                                              type_=type_text(TypeExpr("func", [t for _n, t in node.params] + [node.return_type],
                                                                       function=True))))
        elif isinstance(node, StructDefNode):
            line, column = node.name_site
            entry = table[node.struct_name] = self.add(
                Entry(node.struct_name, "struct", module, line, column, container=container, doc=doc))
            entry.internal = module.internal(node.struct_name)
            self.structs.setdefault(entry.internal, entry)
            for field in node.fields:
                member = entry.members[field.name] = self.add(Entry(
                    field.name, "field", module, field.line, field.column, container=node.struct_name,
                    type_=type_text(field.type_expr) if field.type_expr is not None else None,
                    doc=field_doc(source.lines, field.line)))
                member.texpr = field.type_expr
        elif isinstance(node, EnumDefNode):
            line, column = node.name_site
            entry = table[node.name] = self.add(Entry(node.name, "enum", module, line, column, container=container, doc=doc))
            for (name, m_line, m_column), payload, sites in zip(node.members, node.payloads, node.payload_sites):
                member = entry.members[name] = self.add(Entry(name, "enum_member", module, m_line, m_column, type_=node.name,
                                                              container=node.name, doc=field_doc(source.lines, m_line)))
                if payload:
                    member.signature = f"{name}({', '.join(f'{n} {type_text(t)}' for n, t in payload)})"
                for (field, texpr), (f_line, f_column) in zip(payload, sites):
                    member.members[field] = self.add(Entry(field, "field", module, f_line, f_column, type_=type_text(texpr),
                                                           container=f"{node.name}.{name}"))
        elif isinstance(node, ConstAssignNode):
            at = source.site(node.var_name, node.line, node.column + len("const "))
            if at:
                table[node.var_name] = self.add(Entry(
                    node.var_name, "constant", module, *at, doc=doc,
                    type_=type_text(node.expected_type) if node.expected_type else None))
        elif isinstance(node, ErrorSetNode):
            for name, line, column in node.names:
                if (module, name) not in self.errors and name not in STANDARD_ERRORS:
                    self.errors[module, name] = self.add(Entry(name, "error", module, line, column,
                                                       doc=field_doc(source.lines, line)))

    # ------------------------------------------------------------------- الخرج

    def describe(self, main):
        """قائمة الرموز للخرج: ما عُرّف في الملف الرئيسي، وما استعمله من غيره. بترتيب التعريف ثم الاسم."""
        used = [e for e in self.entries
                if e.module is main or any(r[0] is main for r in e.references)]
        used.sort(key=lambda e: (e.module is not main, e.module is None, e.module.path if e.module else "",
                                 e.line or 0, e.column or 0, e.kind, e.name))
        return [self.describe_entry(e, number) for number, e in enumerate(used)]

    def describe_entry(self, entry, number):
        type_ = entry.type
        if type_ is None and entry.kind in ("variable", "constant", "parameter"):
            type_ = self.types.of_variable(entry)
        references = sorted(set(entry.references), key=lambda r: (r[0].path, r[1], r[2]))
        return {
            "id": number, "name": entry.name, "kind": entry.kind, "type": type_, "signature": entry.signature,
            "container": entry.container, "doc": entry.doc, "pub": entry.pub,
            "definition": None if entry.module is None else {
                "file": entry.module.display, "path": entry.module.path, "standard": entry.module.is_std,
                "line": entry.line, "column": entry.column, "length": entry.length,
            },
            "references": [{"file": module.display, "path": module.path, "line": line, "column": column,
                            "length": len(entry.name), "role": role}
                           for module, line, column, role in references],
        }


def field_doc(lines, line):
    """توثيق حقل أو عضو: أسطر /// فوقه، أو /// في آخر سطره."""
    from .modules import trailing_doc
    return doc_comment(lines, line) or trailing_doc(lines, line)


def nested_types(nodes):
    """تعريفات الهياكل والتعدادات داخل جسم دالة، في أي كتلة منه."""
    for node in nodes:
        if isinstance(node, (StructDefNode, EnumDefNode)):
            yield node
        elif isinstance(node, (ASTNode, list, tuple)) and not isinstance(node, TypeExpr):
            yield from nested_types([v for v in (vars(node).values() if isinstance(node, ASTNode) else node)
                                     if isinstance(v, (ASTNode, list, tuple))])


class Walker:
    """يمرّ على ملف واحد بترتيب القراءة ويسجّل كل استعمال."""

    def __init__(self, index, source):
        self.index, self.source, self.module = index, source, source.module
        self.scopes = []                # نطاقات الدالة الجارية: [الدالة، ثم حالة case بروابط]
        self.function = None

    def run(self):
        for node in self.source.nodes:
            self.visit(node)

    # ------------------------------------------------------------------ التسجيل

    def note(self, entry, name, line, column, role):
        """يسجّل استعمالاً عند أقرب رمز بهذا الاسم. تعريف الاسم نفسه ليس استعمالاً."""
        if entry is None:
            return
        at = self.source.site(name, line, column)
        if at is None or (entry.module is self.module and at == (entry.line, entry.column)):
            return
        entry.references.append((self.module, at[0], at[1], role))

    def define(self, name, kind, line, column, type_=None):
        at = self.source.site(name, line, column)
        if at is None or name == "_":
            return None
        entry = self.index.add(Entry(name, kind, self.module, *at, type_=type_, container=self.function.name if self.function else None))
        entry.owner = self.function.line if self.function else None
        (self.scopes[-1] if self.scopes else self.source.globals)[name] = entry
        return entry

    # ------------------------------------------------------------------ البحث

    def local(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def lookup(self, name):
        return self.local(name) or self.lookup_global(name)

    def lookup_global(self, name):
        found = self.source.globals.get(name)
        if found is not None:
            return found
        for imported in self.source.imports:
            entry = imported.globals.get(name)
            if entry is not None and name not in imported.module.private:
                return entry
        return None

    def callee(self, name):
        """
        ما يُستدعى بالاسم. متغير بالاسم نفسه لا يُستدعى إلا إن كان نوعه func(...)، كما يحكم المحلل: في copy = copy(x) ثم
        copy(copy) المستدعاة هي المدمجة، والوسيط هو المتغير (0.21.0).
        """
        found = self.lookup(name)
        if found is not None and found.kind in ("variable", "parameter", "constant"):
            type_ = self.index.types.of_variable(found) or found.type
            if type_ is None or not type_.startswith("func("):
                outer = self.lookup_global(name)
                if outer is not None and outer.kind in ("function", "struct"):
                    return outer
                if name in BUILTINS and not BUILTINS[name].internal:
                    found = None
        if found is None and name in BUILTINS and not BUILTINS[name].internal:
            forms = SIGNATURES.get(BUILTINS[name].name)
            return self.index.shared_entry(name, "builtin", parse_signature(forms[0])["label"] if forms else None)
        return found

    def alias(self, name):
        """(رمز الوحدة، مصدرها) إن كان الاسم وحدة مستوردة ولا يحجبه متغير محلي."""
        return self.source.aliases.get(name) if self.local(name) is None else None

    @staticmethod
    def exported(source, name):
        if source is None or name in source.module.private:
            return None
        return source.globals.get(name)

    # ------------------------------------------------------------------ الأنواع

    def type(self, texpr):
        if not isinstance(texpr, TypeExpr):
            return
        if texpr.fields is not None:
            self.tuple_fields(texpr)
        for arg in texpr.args:
            self.type(arg)
        if texpr.function or texpr.fallible or texpr.optional or texpr.fields:
            return
        if texpr.qualifier is not None:
            found = self.source.aliases.get(texpr.qualifier)
            if found is not None:
                self.note(found[0], texpr.qualifier, texpr.line, texpr.column - len(texpr.qualifier) - 1, "read")
                self.note(self.exported(found[1], texpr.base), texpr.base, texpr.line, texpr.column, "type")
            return
        if texpr.base not in ARABIC_TYPES and texpr.base not in TYPE_ALIASES:
            self.note(self.lookup(texpr.base), texpr.base, texpr.line, texpr.column, "type")

    def tuple_fields(self, texpr):
        """حقول صف مكتوب: أول كتابة لصيغته تعريفُ حقوله، وما بعدها استعمال."""
        members = self.index.tuples.setdefault(type_text(texpr), {})
        line = texpr.line
        for name, arg in zip(texpr.fields, texpr.args):
            at = self.source.site(name, getattr(arg, "line", 0) or line, (getattr(arg, "column", 0) or texpr.column) - len(name) - 1)
            if at is None:
                continue
            if name not in members:
                members[name] = self.index.add(Entry(name, "field", self.module, *at, type_=type_text(arg),
                                                     container=type_text(texpr)))
                members[name].texpr = arg
            else:
                self.note(members[name], name, *at, "type")

    # ------------------------------------------------------------------- المرور

    def visit(self, node):
        if isinstance(node, TypeExpr):
            return self.type(node)
        if isinstance(node, (list, tuple)):
            for item in node:
                if isinstance(item, (ASTNode, TypeExpr, list, tuple)):
                    self.visit(item)
            return None
        if not isinstance(node, ASTNode):
            return None
        handler = getattr(self, "visit_" + type(node).__name__, None)
        if handler is not None:
            return handler(node)
        for value in list(vars(node).values()):
            if isinstance(value, (ASTNode, TypeExpr, list, tuple)):
                self.visit(value)
        return None

    def visit_ImportNode(self, node):
        pass

    def visit_ErrorSetNode(self, node):
        for name, line, column in node.names:
            if name in STANDARD_ERRORS:             # اسم قياسي أُعيد تعريفه (خطأ): استعمال له
                self.note(self.index.error_entry(name, self.source), name, line, column, "read")

    def visit_ErrorValueNode(self, node):
        self.note(self.index.error_entry(node.name, self.source), node.name, node.line, node.column + len("error."), "read")
        if node.text is not None:
            self.visit(node.text)

    def type_params(self, node, scope):
        for name, (line, column) in zip(getattr(node, "type_params", ()), getattr(node, "type_param_sites", ())):
            entry = self.index.add(Entry(name, "type_parameter", self.module, line, column,
                                         container=getattr(node, "name", None) or getattr(node, "struct_name", None)))
            scope[name] = entry

    def visit_FuncDefNode(self, node):
        saved = self.scopes, self.function
        self.scopes, self.function = [{}], node
        self.type_params(node, self.scopes[0])
        for (name, texpr), (line, column) in zip(node.params, node.param_sites):
            self.type(texpr)
            entry = self.define(name, "parameter", line, column, type_text(texpr))
            if entry is not None:
                entry.container, entry.texpr = node.name, texpr
        self.type(node.return_type)
        self.visit(node.body)
        self.scopes, self.function = saved

    def visit_ExternFuncNode(self, node):
        for (name, texpr), (line, column) in zip(node.params, node.param_sites):
            self.type(texpr)
            self.index.add(Entry(name, "parameter", self.module, line, column, type_=type_text(texpr), container=node.name))
        self.type(node.return_type)

    def visit_StructDefNode(self, node):
        self.scopes.append({})
        self.type_params(node, self.scopes[-1])
        for field in node.fields:
            self.type(field.type_expr)
            self.visit(field.default)
        self.scopes.pop()

    def visit_EnumDefNode(self, node):
        self.scopes.append({})
        self.type_params(node, self.scopes[-1])
        self.type(node.width)
        for payload in node.payloads:
            for _name, texpr in payload:
                self.type(texpr)
        self.scopes.pop()

    def visit_ConstAssignNode(self, node):
        self.type(node.expected_type)
        self.visit(node.value_expr)
        if self.function is not None:
            self.define(node.var_name, "constant", node.line, node.column + len("const "),
                        type_text(node.expected_type) if node.expected_type else None)

    def assign(self, name, line, column, type_=None):
        found = self.local(name)
        if found is None:
            top = self.source.globals.get(name)
            found = top if top is not None and top.kind == "constant" else None
        if found is not None:
            self.note(found, name, line, column, "write")
            return None
        return self.define(name, "variable", line, column, type_)

    def visit_AssignNode(self, node):
        self.type(node.expected_type)
        self.visit(node.value_expr)
        entry = self.assign(node.var_name, node.line, node.column, type_text(node.expected_type) if node.expected_type else None)
        if entry is not None:
            entry.texpr = node.expected_type

    def visit_BindNode(self, node):
        self.visit_AssignNode(node)
        self.visit(node.body)

    def visit_IfNilNode(self, node):
        self.visit(node.value_expr)
        self.assign(node.var_name, node.line, node.column)
        self.visit(node.body)

    def visit_DestructureNode(self, node):
        self.visit(node.value_expr)
        for name, line, column in node.targets:
            if name != "_":
                self.assign(name, line, column)

    def visit_IfErrNode(self, node):
        self.type(node.expected_type)
        self.visit(node.call)
        for name, line, column in node.targets:
            if name != "_":
                entry = self.assign(name, line, column, type_text(node.expected_type) if node.expected_type else None)
                if entry is not None:
                    entry.texpr = node.expected_type
        # err اسم من اللغة، يخص كتلته وحدها: لا موضع يُعرَّف فيه، فتعريفه null كالمدمج
        scope = {"err": self.index.add(Entry("err", "variable", None, None, None, type_="error"))}
        self.scopes.append(scope)
        self.visit(node.body)
        self.scopes.remove(scope)

    def visit_ForInNode(self, node):
        self.visit(node.iterable_expr)
        self.assign(node.item_name, node.line, node.column + len("loop "))
        if node.value_name is not None:
            self.assign(node.value_name, *node.value_site)
        self.visit(node.body)

    def visit_AugAssignNode(self, node):
        self.visit(node.value_expr)
        self.place(node.target)

    def visit_RefNode(self, node):
        self.place(node.place_expr)

    def visit_DerefAssignNode(self, node):
        self.visit(node.target)
        self.visit(node.value_expr)

    def place(self, node):
        """موضع يُكتب فيه: س، أو س[ف]، أو ع.س."""
        if isinstance(node, VarNode):
            self.note(self.lookup(node.name), node.name, node.line, node.column, "write")
        elif isinstance(node, IndexNode):
            self.item(node, "write")
        elif isinstance(node, GetFieldNode):
            self.visit(node.obj_expr)
            self.field(node, "write")
        else:
            self.visit(node)

    def item(self, node, role):
        if isinstance(node.var_name, str):
            self.note(self.lookup(node.var_name), node.var_name, node.line, node.column - len(node.var_name), role)
        else:
            self.visit(node.var_name)
        self.visit(node.index_expr)

    def visit_IndexNode(self, node):
        self.item(node, "read")

    def visit_IndexAssignNode(self, node):
        self.visit(node.value_expr)
        self.item(node, "write")

    def visit_GenericArgsNode(self, node):
        if node.qualifier is not None:                          # وحدة.زوج[نص, عدد](...)
            self.visit(GetFieldNode(node.qualifier, node.name, line=node.line, column=node.column - len(node.name) - 1))
            self.visit(node.type_exprs)
            return
        self.note(self.lookup(node.name), node.name, node.line, node.column - len(node.name), "read")
        self.visit(node.type_exprs)

    def visit_TypeArgNode(self, node):
        self.type(node.texpr)

    def visit_VarNode(self, node):
        self.note(self.lookup(node.name) or (self.alias(node.name) or (None,))[0], node.name, node.line, node.column, "read")

    # ------------------------------------------------------------ الحقول والأعضاء

    def owner_enum(self, obj):
        """التعداد الذي يسمّيه «لون» أو «وحدة.لون» قبل النقطة، وقد سُجّل استعماله، أو None."""
        if isinstance(obj, VarNode) and self.alias(obj.name) is None:
            found = self.lookup(obj.name)
            if found is not None and found.kind == "enum":
                self.note(found, obj.name, obj.line, obj.column, "read")
                return found
        if isinstance(obj, GetFieldNode) and isinstance(obj.obj_expr, VarNode):
            alias = self.alias(obj.obj_expr.name)
            found = self.exported(alias[1], obj.field_name) if alias else None
            if found is not None and found.kind == "enum":
                self.visit_VarNode(obj.obj_expr)
                self.note(found, obj.field_name, obj.line, obj.column + 1, "read")
                return found
        if isinstance(obj, IndexNode) and isinstance(obj.var_name, GetFieldNode):       # وحدة.نتيجة[عدد].تم(...)
            found = self.owner_enum(obj.var_name)
            if found is not None:
                self.visit(obj.index_expr)
            return found
        if isinstance(obj, GenericArgsNode) and obj.qualifier is not None:
            found = self.owner_enum(GetFieldNode(obj.qualifier, obj.name, line=obj.line, column=obj.column - len(obj.name) - 1))
            if found is not None:
                self.visit(obj.type_exprs)
            return found
        if isinstance(obj, (IndexNode, GenericArgsNode)):       # نتيجة[عدد].تم(...)
            name = obj.var_name if isinstance(obj, IndexNode) else obj.name
            found = self.lookup(name) if isinstance(name, str) else None
            if found is not None and found.kind == "enum":
                self.visit(obj)
                return found
        return None

    def field_entry(self, node):
        """رمز الحقل في «ع.س»: بهيكله من المحلل الدلالي، وإلا من النوع المكتوب (دالة معمَّمة، أو ملف فيه خطأ)."""
        owners = self.index.types.field_owners.get((self.module.key, node.line, node.column), ())
        for owner in owners if len(owners) == 1 else ():
            members = self.index.structs[owner].members if owner in self.index.structs else self.index.tuples.get(owner, {})
            if node.field_name in members:
                return members[node.field_name]
        entry, texpr = self.written_as(node.obj_expr)
        if not isinstance(texpr, TypeExpr):
            return None
        if texpr.fields is not None:
            return self.index.tuples.get(type_text(texpr), {}).get(node.field_name)
        # النوع مكتوب في ملف تعريف الاسم، فيُحَل باسمه فيه
        struct = self.type_in(entry.module, texpr)
        return struct.members.get(node.field_name) if struct is not None and struct.kind == "struct" else None

    def written_as(self, obj):
        """(رمز الاسم الذي يبدأ عنده الموضع، نوع الموضع كما كُتب): س، وس.حقل، وس[ف] بنوع عنصره (0.25.0)."""
        if isinstance(obj, IndexNode):
            entry, texpr = self.written_as(VarNode(obj.var_name, line=obj.line, column=obj.column) if isinstance(obj.var_name, str) else obj.var_name)
            if not isinstance(texpr, TypeExpr) or texpr.fields is not None or not texpr.args:
                return entry, None
            texpr = texpr.args[1] if texpr.base in ("map", "dynmap") and len(texpr.args) > 1 else texpr.args[0]
        else:
            entry = self.lookup(obj.name) if isinstance(obj, VarNode) else self.field_entry(obj) if isinstance(obj, GetFieldNode) else None
            texpr = entry.texpr if entry is not None else None
        while isinstance(texpr, TypeExpr) and (texpr.optional or texpr.base == "pointer") and texpr.args:
            texpr = texpr.args[0]
        return entry, texpr

    def type_in(self, module, texpr):
        source = self.index.sources[module.key]
        if texpr.qualifier is not None:
            alias = source.aliases.get(texpr.qualifier)
            return self.exported(alias[1], texpr.base) if alias else None
        if source is self.source:
            return self.lookup(texpr.base)
        found = source.globals.get(texpr.base)
        for imported in source.imports if found is None else ():
            found = found or self.exported(imported, texpr.base)
        return found

    def field(self, node, role):
        self.note(self.field_entry(node), node.field_name, node.line, node.column + 1, role)

    def called_field(self, node):
        """ع.ف(س): حقل من نوع func، أو دالة أو مدمجة معاملها الأول ع."""
        self.note(self.field_entry(node) or self.callee(node.field_name), node.field_name, node.line, node.column + 1, "call")

    def visit_GetFieldNode(self, node):
        enum = self.owner_enum(node.obj_expr)
        if enum is not None:
            self.note(enum.members.get(node.field_name), node.field_name, node.line, node.column + 1, "read")
            return
        if isinstance(node.obj_expr, VarNode):
            alias = self.alias(node.obj_expr.name)
            if alias is not None:
                self.note(alias[0], node.obj_expr.name, node.obj_expr.line, node.obj_expr.column, "read")
                self.note(self.exported(alias[1], node.field_name), node.field_name, node.line, node.column + 1, "read")
                return
        self.visit(node.obj_expr)
        self.field(node, "read")

    def visit_SetFieldNode(self, node):
        self.visit(node.value_expr)
        self.visit(node.obj_expr)
        self.field(node, "write")

    # ----------------------------------------------------------------- النداءات

    def visit_FuncCallNode(self, node):
        target = None
        if node.qualifier is None:
            target = self.callee(node.name)
            self.note(target, node.name, node.line, node.column, "call")
        else:
            owner = VarNode(node.qualifier, line=node.line, column=node.qualifier_column)
            alias = self.alias(node.qualifier)
            enum = self.owner_enum(owner)
            if alias is not None:
                self.visit_VarNode(owner)
                target = self.exported(alias[1], node.name)
                self.note(target, node.name, node.line, node.column, "call")
            elif enum is not None:
                self.note(enum.members.get(node.name), node.name, node.line, node.column, "call")
            else:                       # حقل من نوع func: ع.ف(س)
                self.visit_VarNode(owner)
                self.called_field(GetFieldNode(owner, node.name, line=node.line, column=node.column - 1))
        for name, at in zip(node.arg_names, node.arg_name_positions):
            if name is not None and target is not None and target.kind == "struct":
                self.note(target.members.get(name), name, at[0], at[1], "write")
        self.visit(node.args)

    def visit_CallExprNode(self, node):
        callee = node.callee
        if isinstance(callee, GetFieldNode):
            enum = self.owner_enum(callee.obj_expr)
            if enum is not None:
                self.note(enum.members.get(callee.field_name), callee.field_name, callee.line, callee.column + 1, "call")
            elif isinstance(callee.obj_expr, VarNode) and self.alias(callee.obj_expr.name) is not None:
                self.visit(callee)
            else:
                self.visit(callee.obj_expr)
                self.called_field(callee)
        elif isinstance(callee, IndexNode) and isinstance(callee.var_name, str):
            self.item(callee, "call" if self.is_function(callee.var_name) else "read")
        else:
            self.visit(callee)
        self.visit(node.args)

    def is_function(self, name):
        found = self.lookup(name)
        return found is not None and found.kind in ("function", "struct")

    # ------------------------------------------------------------------- match

    def visit_SwitchNode(self, node):
        self.visit(node.expr)
        for case in node.cases:
            bindings = {}
            for pattern in case.patterns:
                if isinstance(pattern, TaggedUnionPatternNode):
                    self.pattern(pattern, bindings)
                else:
                    self.visit(pattern)
            if bindings:
                self.scopes.append(bindings)
            self.visit(case.body)
            if bindings:
                self.scopes.pop()

    def pattern(self, node, bindings):
        enum = VarNode(node.enum_name, line=node.line, column=node.column)
        if node.qualifier is not None:
            enum = GetFieldNode(VarNode(node.qualifier, line=node.line, column=node.qualifier_column), node.enum_name,
                                line=node.line, column=node.column - 1)
        found = self.owner_enum(enum)
        member = found.members.get(node.member_name) if found is not None else None
        self.note(member, node.member_name, *node.member_position, "read")
        fields = list(member.members.values()) if member is not None else []
        self.scopes.append(bindings)
        for position, (name, (line, column)) in enumerate(zip(node.bindings, node.binding_positions)):
            entry = self.define(name, "variable", line, column)
            if entry is not None and position < len(fields) and self.concrete(found):
                entry.type = fields[position].type
        self.scopes.pop()

    def concrete(self, enum):
        """تعداد بلا معاملات نوع: نوع الرابط هو المكتوب في الحمولة. والمعمَّم نوعه من المحلل."""
        source = self.index.sources[enum.module.key]
        return not any(isinstance(n, EnumDefNode) and n.name == enum.name and n.type_params for n in source.nodes)


def describe_symbols(file_name, code, overlays=None, from_stdin=False):
    """الخرج المنظّم لـ --symbols (docs/tools-contract.md، «الرموز»)."""
    from .language import TOOLS_CONTRACT_VERSION
    ok = True
    try:
        program = load_program(file_name, code, overlays, check_extension=not from_stdin)
    except CompilationFailed as e:
        program, ok = getattr(e, "program", None), False
    symbols = []
    if program is not None:
        if ok:
            types, ok = analyze(program)
        else:
            types = Types()
        symbols = Index(program, types).describe(program.main)
    return {
        "version": SYMBOLS_VERSION, "contract": TOOLS_CONTRACT_VERSION, "ok": ok,
        "file": os.path.basename(file_name),
        "path": os.path.abspath(file_name) if not file_name.startswith("<") else None,
        "symbols": symbols,
    }


def format_symbols_text(info):
    lines = []
    for item in info["symbols"]:
        at = item["definition"]
        where = f"{at['file']}:{at['line']}:{at['column']}" if at else "(built in)"
        shown = item["signature"] or " ".join(x for x in (item["name"], item["type"]) if x)
        lines.append(f"  {item['kind']:<14} {shown}  {where}  ({len(item['references'])} uses)")
    return "\n".join(lines)
