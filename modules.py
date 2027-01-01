# my_compiler/modules.py
"""
تحميل البرنامج متعدد الملفات: حلّ جمل «استورد»، ترتيب الوحدات، وحلّ أسماء الدوال والهياكل بينها.

الصيغة (انظر docs/stdlib-design.md، بند الوحدات):
    استورد مكتبه             # وحدة قياسية، أو ملف library.me بجوار الملف الحالي، أو في مكتبات/ أو MEEM_PATH
    استورد "ادوات/نصوص"      # مسار نسبي لمجلد الملف الحالي
    استورد مكتبه باسم م      # الاسم المؤهَّل: م.دالة

ما يفعله هذا الملف قبل التحليل الدلالي:
  * يحمّل كل ملف مرة واحدة ويرتب الوحدات بحيث يسبق المستورَد مستورِده (الاستيراد الدائري خطأ).
  * يعطي كل دالة وهيكل في وحدة مستوردة اسماً داخلياً مؤهَّلاً (وحدة.اسم)؛ أسماء الملف الرئيسي تبقى كما هي.
    النقطة لا تدخل في اسم يكتبه المستخدم، فلا تتصادم الأسماء الداخلية مع أسمائه.
  * يحلّ كل اسم دالة أو هيكل أو نوع في كل ملف بقاعدة ملفه: تعريفاته، ثم المدمجات. وما يُستورد يُكتب مؤهَّلاً دائماً
    (0.22.0): path.join.
المتغيرات والثوابت لا تُعاد تسميتها: لكل وحدة نطاقها الأعلى في المحلل الدلالي والمولّد.
"""

import os
import sys

from .ast_nodes import (
    ASTNode, TypeExpr, VarNode, GetFieldNode, FuncCallNode, FuncDefNode, StructDefNode, StructFieldNode,
    AssignNode, ConstAssignNode, ImportNode, SetFieldNode, ExternFuncNode, EnumDefNode, ErrorSetNode, CallExprNode,
    NoDefaultNode, TypeArgNode, TaggedUnionPatternNode, IndexNode, GenericArgsNode, ListNode, DictNode,
    ErrorValueNode,
)
from .builtin_funcs import BUILTINS
from .diagnostics import (
    CompilerError, CompilationFailed, PHASE_SEMANTIC, SEVERITY_WARNING, did_you_mean, NAME_DISPLAY,
    related_position,
)
from .lang_types import ARABIC_TYPES, STRUCT_DISPLAY, TYPE_ALIASES, REMOVED_TYPE_NAMES, STANDARD_ERRORS
from .parser import parse_code, surviving_statements

EXTENSION = ".me"               # 0.18.1: كان ".meem"، و".م" حتى 0.17 (".m" مأخوذ لـObjective-C وMATLAB)
OLD_EXTENSIONS = (".meem", ".م")   # امتدادات الإصدارات السابقة: رسالتها تذكر الامتداد الجديد
PROJECT_LIB_DIR = "libraries"
PATH_ENV = "MEEM_PATH"
STDLIB_ENV = "MEEM_STDLIB"          # للاختبارات: مجلد يحل محل المكتبة القياسية المرفقة
SEPARATOR = "."
MAIN_UID = "main~0"              # لا يكتبه أحد: ~ ليست من الأسماء
ENTRY = "main"                   # نقطة البدء، وحدها بلا بادئة


def resource_dir():
    """
    مجلد ملفات المجمّع المرفقة (المكتبة القياسية): دائماً نسبةً لمكان المجمّع نفسه، لا مسار مكتوب.
    في الحزمة المضمَّنة (PyInstaller) هو مجلد الحزمة الداخلي بجوار المنفِّذ؛ وفي غيرها مجلد هذا الملف.
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and bundle:
        return os.path.join(bundle, "my_compiler")
    return os.path.dirname(os.path.abspath(__file__))


def stdlib_dir():
    return os.environ.get(STDLIB_ENV) or os.path.join(resource_dir(), "stdlib")


def stdlib_names():
    folder = stdlib_dir()
    if not os.path.isdir(folder):
        return []
    return sorted(name[:-len(EXTENSION)] for name in os.listdir(folder) if name.endswith(EXTENSION))


def owners_and_ways(name, found):
    """name مذكور بلا مؤهِّل، وهو في وحدة مستوردة أو أكثر [(الوحدة، اسمها هنا)]: (أصحابه، ما يُكتب)."""
    return (f"module{'s' if len(found) > 1 else ''} " + " and ".join(f"'{m.name}'" for m, _a in found),
            " or ".join(f"{alias}.{name}" for _m, alias in found))


class Module:
    """ملف مصدر واحد في البرنامج."""

    def __init__(self, key, path, code, is_main=False, is_std=False):
        self.key = key                  # المسار الحقيقي: هوية الوحدة
        self.path = path
        self.code = code
        self.is_main = is_main
        self.prefixed = False           # الملف الرئيسي في برنامج من عدة ملفات
        self.is_std = is_std
        self.name = os.path.basename(path)[:-len(EXTENSION)] if path.endswith(EXTENSION) else os.path.basename(path)
        self.uid = self.name            # بادئة الأسماء الداخلية (تُجعل فريدة إن تكرر اسم الملف)
        self.display = os.path.basename(path)   # اسم الملف كما يظهر في الرسائل
        self.nodes = []                 # جمل المستوى الأعلى بلا جمل الاستيراد
        self.imports = []               # [(عقدة الاستيراد، الوحدة، الاسم المؤهَّل)]
        self.import_records = []        # كل جملة استيراد ولو فشلت: [(العقدة، الوحدة أو None، الاسم المؤهَّل)] (0.20.3)
        self.functions = {}             # اسم الدالة في المستوى الأعلى -> عقدتها
        self.structs = {}               # اسم الهيكل في المستوى الأعلى -> عقدته
        self.enums = {}                 # اسم التعداد -> عقدته (يُعامل معاملة الهيكل في الأسماء)
        self.constants = {}             # اسم الثابت في المستوى الأعلى -> عقدته
        self.variables = {}             # متغيرات المستوى الأعلى غير الثابتة (خاصة بالوحدة)
        self.private = set()            # ما لم يُسبق بـ pub (0.23.0): لا يراه من يستورد الملف
        self.errors = {}                # اسم خطأ من errors: -> هل هو pub؟
        self.local_defs = set()         # كل دالة وهيكل معرَّف في الملف، في أي مستوى

    def internal(self, name):
        """
        الاسم الداخلي لدالة أو هيكل من هذا الملف. وفي برنامج من عدة ملفات للملف الرئيسي بادئته أيضاً (0.22.1): فالاسم بلا بادئة لا يعني فيه إلا
        مدمجة أو اسماً لم يُعرَّف، ولا يصل اسم في main إلى داخل وحدة.
        """
        return name if self.is_main and (not self.prefixed or name == ENTRY) else f"{self.uid}{SEPARATOR}{name}"

    def exports(self, name):
        """هل الاسم دالة أو هيكل علني في المستوى الأعلى لهذه الوحدة؟"""
        return (name in self.functions or name in self.structs or name in self.enums) and name not in self.private

    def exports_enum(self, name):
        return name in self.enums and name not in self.private

    def exports_constant(self, name):
        return name in self.constants and name not in self.private

    def public_names(self):
        names = list(self.functions) + list(self.structs) + list(self.enums) + list(self.constants)
        return [n for n in names if n not in self.private]


class Program:
    """البرنامج كله: وحداته مرتبة بحيث يسبق المستورَد مستورِده، والملف الرئيسي آخرها."""

    def __init__(self, modules, main, warnings):
        self.modules = modules
        self.main = main
        self.warnings = warnings
        self.multi_file = len(modules) > 1
        self.by_key = {m.key: m for m in modules}

    def describe_imports(self):
        """
        للأدوات (--check --json): ما يستورده الملف الرئيسي مباشرة، وكل ملفات البرنامج. وما لم يوجد ملفه (0.20.3):
        resolved=false وfile وpath وmodule كلها null.
        """
        direct = [{
            "target": node.target, "quoted": node.quoted, "alias": alias,
            "module": imported.name if imported is not None else None,
            "line": node.line, "column": node.column,
            "file": imported.display if imported is not None else None,
            "path": imported.path if imported is not None else None,
            "standard": imported is not None and imported.is_std, "resolved": imported is not None,
        } for node, imported, alias in self.main.import_records]
        files = [{"file": m.display, "path": m.path, "standard": m.is_std, "main": m.is_main}
                 for m in self.modules]
        return direct, files

    def all_nodes(self):
        return [node for module in self.modules for node in module.nodes]


def single_file_program(code, nodes, path="<source>"):
    """برنامج من ملف واحد حُلّل نحوياً من قبل (للأدوات والاختبارات التي لا تمر بالتحميل)."""
    module = Module(path, path, code, is_main=True)
    module.nodes = list(nodes)
    _collect_definitions(module)
    return Program([module], module, [])


class Loader:
    def __init__(self, main_path, main_code, overlays=None):
        self.main_path = os.path.abspath(main_path)
        self.main_dir = os.path.dirname(self.main_path)
        self.main_code = main_code
        # محتوى ملفات لم تُحفظ بعد (من المحرر): المسار الحقيقي -> النص. يُقرأ منها بدل القرص
        self.overlays = {os.path.realpath(path): text for path, text in (overlays or {}).items()}
        self.modules = {}               # المفتاح -> الوحدة
        self.order = []
        self.errors = []
        self.warnings = []
        self.loading = []               # سلسلة الوحدات الجاري تحميلها (لكشف الاستيراد الدائري)

    # ----------------------------------------------------------------- الأخطاء

    def shown(self, path):
        """المسار كما يظهر في الرسائل: نسبةً إلى مجلد الملف الرئيسي حيث أمكن."""
        try:
            relative = os.path.relpath(path, self.main_dir)
        except ValueError:
            return path
        return path if relative.startswith("..") else relative

    def error(self, message, module, node, hint=None, length=1, notes=None, column=None, related=None):
        return CompilerError(
            message, getattr(node, "line", 0), column or getattr(node, "column", 0), module.code,
            kind=PHASE_SEMANTIC, hint=hint, length=length, notes=notes, file=module.display,
            path=module.path, related=related,
        )

    def warn(self, message, module, node, hint=None, length=1, column=None, related=None):
        self.warnings.append(CompilerError(
            message, getattr(node, "line", 0), column or getattr(node, "column", 0), module.code,
            kind=PHASE_SEMANTIC, hint=hint, length=length, severity=SEVERITY_WARNING, file=module.display,
            path=module.path, related=related,
        ))

    def exists(self, path):
        return os.path.realpath(path) in self.overlays or os.path.isfile(path)

    @staticmethod
    def at(kind, module, node=None):
        """موضع مرتبط في ملف وحدة (لحقل related في التشخيص)."""
        return related_position(kind, getattr(node, "line", 0), getattr(node, "column", 0),
                                file=module.display, path=module.path)

    # ----------------------------------------------------------------- التحميل

    def load(self):
        # ملف من المكتبة القياسية يُفحص بنفسه (--check --library، --symbols): يرى دوالها الداخلية كما حين يُستورد
        in_stdlib = os.path.dirname(os.path.realpath(self.main_path)) == os.path.realpath(stdlib_dir())
        main = self.load_module(self.main_path, self.main_code, is_main=True, is_std=in_stdlib)
        modules = self.order
        if not self.errors:
            self.unique_uids(modules)
            self.register_struct_names(modules)
            for module in modules:
                Resolver(self, module).run()
        if len(self.modules) == 1:
            # برنامج من ملف واحد: رسائله بلا اسم ملف، كما كانت
            for item in self.errors + self.warnings:
                item.set_file(None)
        program = Program(modules, main, self.warnings)
        if self.errors:
            failed = CompilationFailed(self.errors, self.warnings)
            failed.program = program            # للأدوات: الملفات والاستيراد معروفة ولو فشل التحميل (0.20.3)
            raise failed
        return program

    def load_module(self, path, code, is_main=False, is_std=False, imported_by=None):
        key = os.path.realpath(path)
        module = Module(key, path, code, is_main=is_main, is_std=is_std)
        module.display = os.path.basename(path) if is_main else self.shown(path)
        if is_std and not is_main:
            # وحدة قياسية: تُذكر بعلامة ثابتة لا بمكان تثبيت المجمّع (المسار الكامل في path)
            module.display = f"<stdlib>/{os.path.basename(path)}"
        self.modules[key] = module
        self.loading.append(module)
        broken = False
        try:
            nodes = parse_code(code)
        except CompilationFailed as e:
            for item in e.errors:
                item.file = module.display
                item.path = module.path
            self.errors.extend(e.errors)
            nodes, broken = surviving_statements(code, e), True
        except CompilerError as e:
            e.attach_source(code)
            e.file = module.display
            e.path = module.path
            self.errors.append(e)
            nodes, broken = surviving_statements(code, e), True

        # ملف فشل تحليله: استيراده يُحَل للأدوات (imports وfiles)، ولا يُبلَّغ إلا خطأ الملف نفسه
        told = (len(self.errors), len(self.warnings))
        module.broken = broken
        seen_statement = False
        aliases = {}
        for node in nodes:
            if not isinstance(node, ImportNode):
                seen_statement = True
                module.nodes.append(node)
                continue
            if seen_statement:
                self.errors.append(self.error(
                    "an 'import' statement after other statements", module, node,
                    hint="write every import statement at the top of the file, before any definition or statement.", length=len("import"),
                ))
                continue
            imported = self.resolve_import(module, node)
            alias = node.alias or (imported.name if imported is not None
                                   else os.path.basename(node.target.replace("\\", "/")).removesuffix(EXTENSION))
            module.import_records.append((node, imported, alias))
            if imported is None:
                continue
            if alias in aliases:
                self.errors.append(self.error(
                    f"the name '{alias}' is used for two modules imported in this file", module, node,
                    hint=f"give one of them another name:  import {node.shown_target()} as other_name",
                    length=len("import"),
                ))
                continue
            aliases[alias] = imported
            module.imports.append((node, imported, alias))

        _collect_definitions(module)
        if broken:
            del self.errors[told[0]:], self.warnings[told[1]:]
        elif not is_main:
            self.check_library_statements(module, imported_by)
        self.loading.pop()
        self.order.append(module)
        return module

    def check_library_statements(self, module, imported_by):
        """ملف المكتبة: تعريفات (دوال، هياكل، تعدادات، أخطاء، ثوابت) وتهيئة متغيرات فقط."""
        for node in module.nodes:
            if isinstance(node, (FuncDefNode, StructDefNode, ConstAssignNode, AssignNode, ExternFuncNode, EnumDefNode,
                                 ErrorSetNode, NoDefaultNode)):
                continue
            notes = related = None
            if imported_by is not None:
                importer, import_node = imported_by
                notes = [f"imported from {importer.display}, line {import_node.line}"]
                related = [self.at("imported_from", importer, import_node)]
            self.errors.append(self.error(
                "this file is a program, not a library: it has an executable statement at the top level", module, node,
                hint="a library file holds definitions (functions, structs, constants) and variable initialization only; move this statement into a function, or run the file as a program of its own instead of importing it.",
                notes=notes, related=related,
            ))
            return

    # ------------------------------------------------------------ حلّ الاستيراد

    def resolve_import(self, module, node):
        located = self.locate(module, node)
        if located is None:
            return None
        path, is_std = located
        key = os.path.realpath(path)
        for position, loading in enumerate(self.loading):
            if loading.key == key:
                chain = [m.name for m in self.loading[position:]] + [loading.name]
                self.errors.append(self.error(
                    "a circular import: " + " ← ".join(chain), module, node,
                    hint="two modules do not each import the other; move what they share into a third module that both import.",
                    length=len("import"),
                ))
                return None
        if key in self.modules:
            return self.modules[key]
        try:
            if key in self.overlays:
                code = self.overlays[key]
            else:
                with open(path, "rb") as f:
                    code = f.read().decode("utf-8")
        except UnicodeDecodeError:
            self.errors.append(self.error(
                f"the imported file '{self.shown(path)}' is not UTF-8", module, node, length=len("import"),
            ))
            return None
        return self.load_module(path, code, is_std=is_std, imported_by=(module, node))

    def locate(self, module, node):
        """يرجع (مسار الملف، هل هو من المكتبة القياسية) أو None بعد تسجيل الخطأ."""
        here = os.path.dirname(module.path)
        if node.quoted:
            # الفاصل \ (مسارات ويندوز) يُقبل كالفاصل /
            target = node.target.replace("\\", "/")
            target = target if target.endswith(EXTENSION) else target + EXTENSION
            path = os.path.normpath(os.path.join(here, target))
            if self.exists(path):
                return path, False
            self.errors.append(self.error(
                f"the imported file does not exist: {self.shown(path)}", module, node,
                hint="the path between the quotes is relative to this file's directory.", length=len("import"),
            ))
            return None

        file_name = node.target + EXTENSION
        standard = os.path.join(stdlib_dir(), file_name)
        local = os.path.join(here, file_name)
        project = os.path.join(self.main_dir, PROJECT_LIB_DIR, file_name)
        extra = [os.path.join(folder, file_name)
                 for folder in os.environ.get(PATH_ENV, "").split(os.pathsep) if folder]

        # 0.24.0: ملف المبرمج يغلب القياسية بالاسم نفسه، فوحدة تُضاف إلى المكتبة لاحقاً لا تكسر برنامجاً له ملف باسمها. ووحدات المكتبة تستورد
        # بعضها دائماً، ولا ترى ملفات المبرمج. والملف نفسه ليس وحدة له: fs.me الذي يكتب import fs يريد القياسية
        if module.is_std and os.path.isfile(standard):
            return standard, True
        searched = [local, project] + extra
        for path in searched:
            if self.exists(path) and os.path.realpath(path) not in (os.path.realpath(module.path), os.path.realpath(standard)):
                return path, False
        if os.path.isfile(standard):
            return standard, True
        available = stdlib_names() + [
            name[:-len(EXTENSION)] for name in os.listdir(here) if name.endswith(EXTENSION)
        ] if os.path.isdir(here) else stdlib_names()
        places = ", ".join(self.shown(p) for p in searched)
        self.errors.append(self.error(
            f"the module '{node.target}' does not exist", module, node,
            hint=did_you_mean(node.target, available, extra="check the file's name and that it sits beside this file."),
            notes=[f"it was looked for in: {places}, the standard library"], length=len("import"),
        ))
        return None

    # ---------------------------------------------------------- الأسماء الداخلية

    @staticmethod
    def unique_uids(modules):
        """ملفان باسم واحد في مجلدين: بادئة الأسماء الداخلية تُميَّز برقم."""
        # الاسم بلا رقم لوحدة المكتبة وحدها (0.24.0): os.exit لا ترجع، وقد يكون للمبرمج os.me فيها exit ترجع
        used = {name: 1 for name in stdlib_names()}
        for module in modules:
            if module.is_main:
                module.prefixed, module.uid = len(modules) > 1, MAIN_UID
                continue
            if module.is_std:
                module.uid = module.name
                continue
            count = used.get(module.name, 0) + 1
            used[module.name] = count
            module.uid = module.name if count == 1 else f"{module.name}~{count}"

    @staticmethod
    def register_struct_names(modules):
        """اسم الهيكل كما يظهر للمستخدم: الاسم وحده، ومع الوحدة إن عُرّف الاسم في أكثر من ملف."""
        STRUCT_DISPLAY.clear()
        NAME_DISPLAY.clear()
        # الوحدة تُذكر باسم ملفها؛ فإن تكرر الاسم في مجلدين ذُكرت بمسارها (ادوات/شكل)
        stems = {}
        for module in modules:
            stems[module.name] = stems.get(module.name, 0) + 1
        label = {m.key: (m.name if stems[m.name] == 1 else m.display[:-len(EXTENSION)]) for m in modules}
        owners = {}
        for module in modules:
            for name in module.errors:
                if module.internal(name) != name:
                    NAME_DISPLAY[module.internal(name)] = name
            for name in module.local_defs:
                owners.setdefault(name, []).append(module)
        for name, mods in owners.items():
            for module in mods:
                internal = module.internal(name)
                if internal == name:
                    continue                # تعريف في الملف الرئيسي: اسمه هو هو
                shown = name if len(mods) == 1 or module.is_main else f"{label[module.key]}{SEPARATOR}{name}"
                NAME_DISPLAY[internal] = shown
                if name in module.local_defs_structs:
                    STRUCT_DISPLAY[internal] = shown


def _walk_definitions(nodes, functions, structs):
    """كل دالة وهيكل معرَّف في الملف، في أي مستوى (داخل الدوال والكتل)."""
    stack = list(nodes)
    while stack:
        node = stack.pop()
        if isinstance(node, (FuncDefNode, ExternFuncNode)):
            functions.add(node.name)
        elif isinstance(node, StructDefNode):
            structs.add(node.struct_name)
        elif isinstance(node, EnumDefNode):
            structs.add(node.name)
        if isinstance(node, ASTNode):
            for value in vars(node).values():
                if isinstance(value, (ASTNode, list, tuple)):
                    stack.append(value)
        elif isinstance(node, (list, tuple)):
            stack.extend(item for item in node if isinstance(item, (ASTNode, list, tuple)))


def _collect_definitions(module):
    for node in module.nodes:
        public = getattr(node, "pub", False)
        name = None
        if isinstance(node, (FuncDefNode, ExternFuncNode)):
            name = node.name
            module.functions[name] = node
        elif isinstance(node, StructDefNode):
            name = node.struct_name
            module.structs[name] = node
        elif isinstance(node, EnumDefNode):
            name = node.name
            module.enums[name] = node
        elif isinstance(node, ConstAssignNode):
            name = node.var_name
            module.constants[name] = node
        elif isinstance(node, AssignNode):
            module.variables.setdefault(node.var_name, node)
        elif isinstance(node, ErrorSetNode):
            for error_name, _line, _column in node.names:
                module.errors[error_name] = public
        if not public and name is not None:
            module.private.add(name)
    functions, structs = set(), set()
    _walk_definitions(module.nodes, functions, structs)
    module.local_defs = functions | structs
    module.local_defs_structs = structs


class Resolver:
    """يحلّ أسماء الدوال والهياكل والأنواع والأسماء المؤهَّلة في ملف واحد ويكتب مكانها الأسماء الداخلية."""

    def __init__(self, loader, module):
        self.loader = loader
        self.module = module
        self.aliases = {alias: imported for _node, imported, alias in module.imports}

    def error(self, message, node, **kwargs):
        self.loader.errors.append(self.loader.error(message, self.module, node, **kwargs))

    @staticmethod
    def definition(module, name):
        """عقدة تعريف اسم في المستوى الأعلى لوحدة (لموضعه في related)، أو None."""
        return (module.functions.get(name) or module.structs.get(name) or module.enums.get(name)
                or module.constants.get(name))

    def run(self):
        module = self.module
        self.check_public()
        module.nodes = [self.visit(node) for node in module.nodes]

    # -------------------------------------------------------------- حلّ الأسماء

    def distinct_imports(self):
        """الوحدات المستوردة في هذا الملف، كل وحدة مرة (ولو استُوردت باسمين) مع أول اسم مؤهَّل لها."""
        seen = {}
        for _node, imported, alias in self.module.imports:
            seen.setdefault(imported.key, (imported, alias))
        return list(seen.values())

    def providers(self, name):
        return [(imported, alias) for imported, alias in self.distinct_imports() if imported.exports(name)]

    def callable_name(self, name, node, length=None):
        """الاسم الداخلي لدالة أو هيكل يُذكر غير مؤهَّل، أو الاسم نفسه إن لم يُعرَّف في ملف (مدمجة أو خطأ)."""
        builtin = BUILTINS.get(name)
        if builtin is not None and builtin.keyword:
            return name
        if name in self.module.local_defs:
            return self.module.internal(name)
        if builtin is None:
            self.unqualified(name, node, self.providers(name))
        return name

    def unqualified(self, name, node, found, column=None):
        """ما يُستورد يُكتب مؤهَّلاً (0.22.0): path.join لا join. فاسم يُضاف إلى مكتبة لا يغيّر برنامجاً مكتوباً."""
        if found:
            owners, ways = owners_and_ways(name, found)
            self.error(f"'{name}' belongs to the {owners}. write {ways}", node, length=len(name), column=column,
                       related=[self.loader.at("candidate", m, self.definition(m, name)) for m, _a in found])

    def ufcs_candidates(self, name):
        """
        الاستدعاء الموحَّد س.ف(...) = ف(س, ...) (0.12.0، design-numerics القسم 8.1): مرشحو ف بالترتيب. دالة الملف نفسه أو
        مدمجة تغلبان؛ وإلا دوال الوحدات المستوردة بالاسم القصير ([(الاسم المؤهَّل كما يُكتب، الاسم الداخلي)])، والمحلل
        يختار ما يقبل معامله الأول نوع س، والتعدد خطأ ترجمة (قرار المالك س7).
        """
        if name in self.module.local_defs:
            return [(name, self.module.internal(name))]
        if BUILTINS.get(name) is not None:
            return [(name, name)]
        found, seen = [], set()
        for alias, imported in self.aliases.items():
            if imported.exports(name) and imported.internal(name) not in seen:
                seen.add(imported.internal(name))
                found.append((f"{alias}.{name}", imported.internal(name)))
        return found

    def qualified(self, alias, member, node, want):
        """عضو وحدة مستوردة بالاسم المؤهَّل. want: "callable" أو "constant". يرجع الوحدة أو None بعد الخطأ."""
        imported = self.aliases[alias]
        ok = imported.exports(member) if want == "callable" else imported.exports_constant(member)
        if ok:
            return imported
        if member in imported.private:
            self.not_pub(member, imported, node)
        # 0.20.0 (البند 1): لا متغيرات في الوحدات، فلا «متغير خاص بالوحدة» (E0083 متقاعد)
        elif want == "constant" and imported.exports(member):
            self.error(
                f"'{alias}.{member}' is a function or a struct, not a constant", node,
                hint=f"to call it write {alias}.{member}(...) with the brackets.", length=len(member),
            )
        elif want == "callable" and imported.exports_constant(member):
            self.error(f"'{alias}.{member}' is a constant, not a function", node, length=len(member))
        else:
            self.error(
                f"the module '{imported.name}' does not hold '{member}'", node,
                hint=SLOTS_WORDS[member] if imported.is_std and member in SLOTS_WORDS else did_you_mean(member, imported.public_names(),
                                  extra="what it holds: " + ", ".join(imported.public_names())),
                length=len(member),
            )
        return None

    def not_pub(self, name, imported, node, column=None):
        """اسم خاص بملفه (0.23.0)."""
        self.error(f"'{name}' belongs to {imported.display} alone. write 'pub' before it in {imported.display}", node, length=len(name), column=column,
                   related=[self.loader.at("definition", imported, self.definition(imported, name))])

    def error_owner(self, name, node):
        """الاسم الداخلي لخطأ كُتب error.name: من هذا الملف، أو pub في ملف مستورد، أو قياسي."""
        if name in STANDARD_ERRORS or name in self.module.errors:
            return name if name in STANDARD_ERRORS else self.module.internal(name)
        found = [m for m, _a in self.distinct_imports() if m.errors.get(name)]
        if len(found) == 1:
            return found[0].internal(name)
        if found:
            self.error(f"the error '{name}' is 'pub' in {' and in '.join(m.display for m in found)}, and they are two errors", node,
                       length=len("error.") + len(name), hint="give one of them another name.")
            return found[0].internal(name)
        hidden = next((m for m, _a in self.distinct_imports() if name in m.errors), None)
        if hidden is not None:
            self.error(f"the error '{name}' belongs to {hidden.display} alone. write 'pub' before 'errors:' in {hidden.display}", node,
                       length=len("error.") + len(name))
            return hidden.internal(name)
        return name

    def error_names(self, node):
        """errors: اسمها الداخلي بملفها، كالدوال. واسم هو pub في ملف مستورد لا يُعرَّف ثانية: يبدو خطأً واحداً وهما اثنان."""
        for name, line, column in node.names:
            owner = next((m for m, _a in self.distinct_imports() if m.errors.get(name)), None)
            if owner is not None and name not in STANDARD_ERRORS:
                self.error(f"the error '{name}' is already 'pub' in {owner.display}, which this file imports", ErrorValueNode(name, line=line, column=column),
                           length=len(name), hint=f"remove it here and use that one: error.{name}. or give this one another name.")
        node.names = [(name if name in STANDARD_ERRORS else self.module.internal(name), line, column) for name, line, column in node.names]

    # -------------------------------------------------------------- pub تذكر ما هو خاص

    def check_public(self):
        """ما يراه المستورد لا يذكر نوعاً لا يراه: توقيع pub func، وحقول pub struct، وحمولات pub enum، ونوع pub const المكتوب."""
        module = self.module

        def hidden(texpr):
            if not isinstance(texpr, TypeExpr) or texpr.base in own:
                return None
            if getattr(texpr, "qualifier", None) is None and texpr.base in module.private and texpr.base in module.local_defs_structs:
                return texpr
            return next((h for h in map(hidden, texpr.args) if h is not None), None)

        for node in module.nodes:
            if not getattr(node, "pub", False):
                continue
            if isinstance(node, (FuncDefNode, ExternFuncNode)):
                what, name, types = "the function", node.name, [t for _n, t in node.params] + [node.return_type]
            elif isinstance(node, StructDefNode):
                what, name, types = "the struct", node.struct_name, [f.type_expr for f in node.fields]
            elif isinstance(node, EnumDefNode):
                what, name, types = "the enum", node.name, [t for payload in node.payloads for _n, t in payload or []]
            elif isinstance(node, ConstAssignNode):
                what, name, types = "the constant", node.var_name, [node.expected_type]
            else:
                continue
            own = set(getattr(node, "type_params", None) or ())         # func f[T](x T): T معاملها
            found = next((h for h in map(hidden, types) if h is not None), None)
            if found is not None:
                self.error(f"{what} '{name}' is 'pub' and names the type '{found.base}', which belongs to this file alone",
                           VarNode(found.base, line=found.line or node.line, column=found.column or node.column), length=len(found.base),
                           hint=f"write 'pub' before '{found.base}' too, or remove it from '{name}'.",
                           related=[self.loader.at("definition", module, self.definition(module, found.base))])

    def type_expr(self, texpr, node):
        if texpr is None or not isinstance(texpr, TypeExpr):
            return texpr
        qualifier = getattr(texpr, "qualifier", None)
        base = texpr.base
        if qualifier is not None:
            if qualifier not in self.aliases:
                self.error(
                    f"'{qualifier}' is not a module imported in this file", node,
                    hint=did_you_mean(qualifier, list(self.aliases)), length=len(qualifier), column=texpr.column,
                )
                return texpr
            imported = self.aliases[qualifier]
            if (base in imported.structs or base in imported.enums) and base not in imported.private:
                base = imported.internal(base)
            elif base in imported.private:
                self.not_pub(base, imported, node, column=texpr.column)
                return texpr
            else:
                self.error(
                    f"the module '{imported.name}' holds no struct named '{base}'", node,
                    hint=did_you_mean(base, [n for n in imported.structs if n not in imported.private]),
                    length=len(base), column=texpr.column,
                )
                return texpr
        elif (base not in ARABIC_TYPES and base not in TYPE_ALIASES
              and base not in REMOVED_TYPE_NAMES and base not in ("!", "?", "void")):
            # الاسم المركّب الذي ليس حاوية مدمجة هو نوع معمَّم من هذا الملف أو من مستورد
            # (كومة[ن]، 0.17.0): يُؤهَّل كالاسم المفرد. وقبلها كانت الأقواس تعني حاوية دائماً.
            base = self.type_name(base, node, texpr.column)
        args = [a if isinstance(a, int) else self.type_expr(a, node) for a in texpr.args]
        return TypeExpr(base, args, line=texpr.line, column=texpr.column, function=getattr(texpr, "function", False),
                        fallible=getattr(texpr, "fallible", False), optional=getattr(texpr, "optional", False),
                        error_set=getattr(texpr, "error_set", None), fields=getattr(texpr, "fields", None),
                        # 0.20.0 (البند 5): «&» علامة المعامل المرجع، تبقى بعد تأهيل الاسم
                        by_ref=getattr(texpr, "by_ref", False), take=getattr(texpr, "take", False))

    def enum_name(self, name, node):
        """اسم تعداد يُذكر غير مؤهَّل (لون.احمر، لكل ل في لون): اسمه الداخلي، وغيره يبقى كما هو."""
        if name in self.module.enums:
            return self.module.internal(name)
        if name in self.module.local_defs:
            return name
        return name                 # ومن وحدة أخرى: مؤهَّل، والمحلل يقول ذلك إن لم يكن متغيراً

    def type_name(self, name, node, column):
        """اسم هيكل في موضع نوع: بقاعدة الدوال نفسها، مقصوراً على الهياكل."""
        if name in self.module.local_defs:
            return self.module.internal(name)
        self.unqualified(name, node, [(m, a) for m, a in self.distinct_imports()
                                      if (name in m.structs or name in m.enums) and name not in m.private], column)
        return name

    def tagged_pattern(self, node):
        """اسم التعداد في نمط «case شكل.دائرة(نق)» أو «case وحدة.شكل.دائرة(نق)» (0.20.3): اسمه الداخلي."""
        alias, node.qualifier = node.qualifier, None
        if alias is None:
            if node.enum_name not in self.module.local_defs:
                self.unqualified(node.enum_name, node, [(m, a) for m, a in self.distinct_imports() if m.exports_enum(node.enum_name)])
            node.enum_name = self.enum_name(node.enum_name, node)
        elif alias not in self.aliases:
            self.error(
                f"'{alias}' is not a module imported in this file", node,
                hint=did_you_mean(alias, list(self.aliases)), length=len(alias), column=node.qualifier_column,
            )
        elif self.aliases[alias].exports_enum(node.enum_name):
            node.enum_name = self.aliases[alias].internal(node.enum_name)
        elif self.qualified(alias, node.enum_name, node, "callable") is not None:
            imported = self.aliases[alias]
            self.error(f"the module '{imported.name}' does not hold '{node.enum_name}'", node, length=len(node.enum_name),
                       hint="a 'case' with fields names a member of a tagged union: "
                            f"{alias}.EnumName.member(field).")

    # ---------------------------------------------------------------- بناء معمَّم بأنواع مكتوبة (0.21.0)

    def written_type(self, expr):
        """تعبير الفهرسة مقروءاً نوعاً، ومعه «وحدة.نوع»: عدد64، قائمة[نص]، lib.Box[i64]. أو None."""
        if isinstance(expr, TypeArgNode):
            return expr.texpr
        if isinstance(expr, VarNode):
            return TypeExpr(expr.name, line=expr.line, column=expr.column)
        if isinstance(expr, GetFieldNode) and isinstance(expr.obj_expr, VarNode):
            return TypeExpr(expr.field_name, line=expr.line, column=expr.column + 1, qualifier=expr.obj_expr.name)
        if isinstance(expr, IndexNode):
            base = self.written_type(VarNode(expr.var_name, line=expr.line, column=expr.column)
                                     if isinstance(expr.var_name, str) else expr.var_name)
            inner = self.written_type(expr.index_expr)
            if base is not None and inner is not None and not base.args:
                return TypeExpr(base.base, (inner,), line=base.line, column=base.column, qualifier=getattr(base, "qualifier", None))
        return None

    def generic_name(self, name, qualifier, node):
        """الاسم الداخلي لهيكل أو تعداد معمَّم ذُكر بأنواعه في تعبير، أو None إن لم يكن كذلك."""
        if qualifier is not None:
            if qualifier not in self.aliases:
                return None
            imported = self.aliases[qualifier]
            definition = imported.structs.get(name) or imported.enums.get(name)
            if definition is None or not definition.type_params:
                return None
            return imported.internal(name) if self.qualified(qualifier, name, node, "callable") is not None else None
        definition = self.module.structs.get(name) or self.module.enums.get(name)
        return self.module.internal(name) if definition is not None and definition.type_params else None

    def generic_callee(self, holder):
        """
        lib.Result[i64].done(5)، وlib.Box[i64](4)، وBox[i64](4) داخل وحدتها: الاسم يُحَل إلى الداخلي وأنواعه معه، فيراه المحلل
        كأنه من ملفه. وما ليس اسمه معمَّماً فهرسة كما هو.
        """
        if isinstance(holder, GenericArgsNode):
            name = self.generic_name(holder.name, holder.qualifier.name if holder.qualifier is not None else None, holder)
            holder.qualifier = None
            if name is not None:
                holder.name = name
            holder.type_exprs = [self.type_expr(t, holder) for t in holder.type_exprs]
        elif isinstance(holder, IndexNode):
            place = holder.var_name
            qualified = isinstance(place, GetFieldNode) and isinstance(place.obj_expr, VarNode)
            if not (qualified or isinstance(place, str)):
                return
            name = self.generic_name(place.field_name if qualified else place, place.obj_expr.name if qualified else None, holder)
            written = self.written_type(holder.index_expr) if name is not None and name != place else None
            if written is not None:
                holder.var_name = name
                holder.index_expr = TypeArgNode(written, line=written.line, column=written.column)

    # ---------------------------------------------------------------- المرور

    def visit(self, node):
        if isinstance(node, list):
            return [self.visit(item) for item in node]
        if isinstance(node, tuple):
            return tuple(self.visit(item) for item in node)
        if isinstance(node, TypeExpr) or not isinstance(node, ASTNode):
            return node

        if isinstance(node, GetFieldNode) and isinstance(node.obj_expr, VarNode) \
                and node.obj_expr.name in self.aliases and self.aliases[node.obj_expr.name].exports_enum(node.field_name):
            # وحدة.تعداد (في وحدة.تعداد.عضو، ووحدة.تعداد(ع) استدعاء): اسم التعداد الداخلي
            enum = VarNode(self.aliases[node.obj_expr.name].internal(node.field_name), line=node.line,
                           column=node.column + 1)
            return enum

        if isinstance(node, VarNode):
            node.name = self.enum_name(node.name, node)
            return node

        if isinstance(node, TaggedUnionPatternNode):
            self.tagged_pattern(node)
            return node

        if isinstance(node, ErrorSetNode):
            self.error_names(node)
            return node

        if isinstance(node, ErrorValueNode):
            node.name = self.error_owner(node.name, node)
            node.text = self.visit(node.text)
            return node

        if isinstance(node, GetFieldNode) and isinstance(node.obj_expr, VarNode) \
                and node.obj_expr.name in self.aliases:
            # وحدة.ثابت، ووحدة.دالة قيمةً (0.22.1)
            provider = self.aliases[node.obj_expr.name]
            if node.field_name in provider.functions and node.field_name not in provider.private:
                return VarNode(provider.internal(node.field_name), line=node.line, column=node.column + 1)
            imported = self.qualified(node.obj_expr.name, node.field_name, node, "constant")
            if imported is None:
                return node
            constant = VarNode(node.field_name, line=node.line, column=node.column + 1)
            constant.module_key = imported.key
            return constant

        if isinstance(node, SetFieldNode) and isinstance(node.obj_expr, VarNode) \
                and node.obj_expr.name in self.aliases:
            imported = self.aliases[node.obj_expr.name]
            self.error(
                f"cannot assign to '{node.obj_expr.name}.{node.field_name}': what the module '{imported.name}' exports are constants, functions and structs, and they are not changed from outside it", node,
                hint="if you need to change state in the module, have it expose a function that does so.",
                length=len(node.obj_expr.name),
            )

        if isinstance(node, CallExprNode) and isinstance(node.callee, (IndexNode, GenericArgsNode)):
            self.generic_callee(node.callee)
        elif isinstance(node, GetFieldNode) and isinstance(node.obj_expr, (IndexNode, GenericArgsNode)):
            self.generic_callee(node.obj_expr)          # Tree[i64].pair(...)، وTree[i64].leaf بلا نداء (0.22.1)
        if isinstance(node, CallExprNode) and isinstance(node.callee, GetFieldNode) \
                and not hasattr(node, "ufcs_candidates"):
            # تعبير.ف(...) (س.قص().حروف_كبيرة()): الاستدعاء الموحَّد إن لم يكن ف حقلاً من نوع داله (المحلل يحسم)
            node.ufcs_candidates = self.ufcs_candidates(node.callee.field_name)
        if isinstance(node, FuncCallNode):
            qualifier = getattr(node, "qualifier", None)
            builtin = BUILTINS.get(node.name) if qualifier is None else None
            for position in getattr(builtin, "type_args", ()):
                # وسيط نوع لمدمجة (احجز(نقطة, 3)، حجم_النوع(نقطة)): اسم هيكل يُحَل كما في مواضع الأنواع
                arg = node.args[position] if position < len(node.args) else None
                if isinstance(arg, VarNode):
                    arg.name = self.type_name(arg.name, arg, arg.column)
            if qualifier is not None:
                if qualifier not in self.aliases:
                    # ليست وحدة: استدعاء حقل من نوع داله(...) (ع.ف(س))؛ والمحلل الدلالي يرفضه إن لم يكن ع متغيراً
                    owner = VarNode(qualifier, line=node.line, column=node.qualifier_column)
                    field = GetFieldNode(owner, node.name, line=node.line, column=node.column - 1)
                    call = CallExprNode(field, node.args, line=node.line, column=node.column + len(node.name))
                    call.not_module_hint = did_you_mean(
                        qualifier, list(self.aliases),
                        extra="a call after a dot (name.function(...)) is for an imported module's functions, or for a field of a func(...) type.",
                    )
                    call.ufcs_candidates = self.ufcs_candidates(node.name)
                    return self.visit(call)
                else:
                    imported = self.qualified(qualifier, node.name, node, "callable")
                    if imported is not None:
                        if imported.is_std and imported.name in STD_DISPATCH and node.name in STD_DISPATCH[imported.name]:
                            # دالة واحدة لنوعين (ملفات.اغلق للقارئ والكاتب، 0.14.0): المحلل يختار بنوع الوسيط
                            node.std_dispatch = (node.name, imported.internal)
                        node.name = imported.internal(node.name)
                node.qualifier = None
            else:
                node.name = self.callable_name(node.name, node)
        elif isinstance(node, ExternFuncNode):
            node.name = self.module.internal(node.name)
            # أنواع توقيعه أنواع C؛ والهياكل فيها (مؤشر[هيكل_سي]) تُحَل كما في الدوال
            node.params = [(pname, self.type_expr(ptype, node)) for pname, ptype in node.params]
            node.return_type = self.type_expr(node.return_type, node)
        elif isinstance(node, FuncDefNode):
            node.name = self.module.internal(node.name)
            node.params = [(pname, self.type_expr(ptype, node)) for pname, ptype in node.params]
            node.return_type = self.type_expr(node.return_type, node)
        elif isinstance(node, StructDefNode):
            node.struct_name = self.module.internal(node.struct_name)
        elif isinstance(node, EnumDefNode):
            node.name = self.module.internal(node.name)
            # 0.22.1: كانت أنواع الحمولة تبقى كما كُتبت، فلا يُعرف منها نوع من الوحدة نفسها
            node.payloads = [[(fname, self.type_expr(ftype, node)) for fname, ftype in fields] if fields else fields for fields in node.payloads]
        elif isinstance(node, StructFieldNode):
            node.type_expr = self.type_expr(node.type_expr, node)
        elif isinstance(node, (AssignNode, ConstAssignNode)):
            node.expected_type = self.type_expr(node.expected_type, node)
        elif isinstance(node, TypeArgNode):
            node.texpr = self.type_expr(node.texpr, node)
        elif isinstance(node, (ListNode, DictNode)):
            node.types = [self.type_expr(t, node) for t in node.types]

        for key, value in list(vars(node).items()):
            if isinstance(value, (ASTNode, list, tuple)) and not isinstance(value, TypeExpr):
                setattr(node, key, self.visit(value))
        return node


# دوال Slots التي صارت كلمات القائمة نفسها (0.26.0)
SLOTS_WORDS = {
    "slot_add": "a Slots has the words of a dynlist since 0.26:  h = append(units, item)",
    "slot_take": "a Slots has the words of a dynlist since 0.26:  item = remove(units, h)",
    "slot_find": "a handle is the index since 0.26:  units[h]   and when it may be dead:  unit = &units[h] ifnil:   or  contains(units, h)",
    "slot_handle": "a loop gives the handle since 0.26:  loop h, unit in units:",
    "slot_len": "a Slots has the words of a dynlist since 0.26:  len(units)",
}

# دوال وحدات قياسية تختار المحلل تنفيذها بنوع الوسيط (لا تحميل للدوال في اللغة): الوحدة -> الاسم -> {نوع: الدالة}
# و"*join": وسائطها بعد الأول تُدمج نصاً واحداً بـ دمج_نصوص (ملفات.اكتب(ك, "س=", 3)، design-0.11 القسم 3.3)
STD_DISPATCH = {
    "fs": {"close": {"Writer": "_close_writer"}, "write": "*join", "write_line": "*join",
           # الشريحة داخل danger كما كانت، وغيرها dynlist[byte] (0.22.1)
           "read_bytes": {"slice": "_read_into"}, "write_bytes": {"slice": "_write_slice"}, "write_file_bytes": {"slice": "_write_file_slice"}},
}


def load_program(main_path, main_code, overlays=None, check_extension=False):
    """
    يحمّل الملف الرئيسي وكل ما يستورده. يرفع CompilationFailed عند أي خطأ تحميل أو نحو أو أسماء.
    overlays: {مسار ملف: نصه} لملفات مستوردة لم تُحفظ بعد؛ تُقرأ منه بدل القرص.
    check_extension: الملف الرئيسي ملف على القرص سمّاه المستخدم (لا --stdin): امتداده .me وحده (0.11.0، و.me منذ 0.18.1).
    """
    if check_extension and not main_path.endswith(EXTENSION):
        name = os.path.basename(main_path)
        stem = os.path.splitext(name)[0]
        old = next((ext for ext in OLD_EXTENSIONS if name.endswith(ext)), None)
        hint = f"rename the file to {stem or name}{EXTENSION}"
        if old:
            hint += f" ('{old}' was the extension before 0.18.1; the tool scripts/ar2en.py renames it for you)"
        raise CompilationFailed([CompilerError(
            f"'{name}' does not end in .me: the main file must be a Meem source file", 1, 1, main_code,
            kind=PHASE_SEMANTIC, hint=hint, length=1,
            file=name, path=main_path,
        )], [])
    return Loader(main_path, main_code, overlays).load()


def list_modules(base_dir, main_dir=None):
    """
    الوحدات التي يجدها «استورد اسم» من ملف في base_dir (للمحرر: --list-modules)، بترتيب البحث:
    مجلد الملف، ثم libraries/ في جذر المشروع (main_dir)، ثم مجلدات MEEM_PATH، ثم القياسية (0.24.0: كانت أولاً).
    الاسم الذي يظهر في مستوى أسبق يحجب ما بعده (shadowed).
    """
    main_dir = main_dir or base_dir
    places = [("local", base_dir), ("project", os.path.join(main_dir, PROJECT_LIB_DIR))]
    places += [("path", folder) for folder in os.environ.get(PATH_ENV, "").split(os.pathsep) if folder]
    places.append(("standard", stdlib_dir()))
    found, seen = [], set()
    for origin, folder in places:
        if not os.path.isdir(folder):
            continue
        for file_name in sorted(os.listdir(folder)):
            if not file_name.endswith(EXTENSION):
                continue
            name = file_name[:-len(EXTENSION)]
            found.append({
                "name": name, "origin": origin, "path": os.path.join(folder, file_name),
                "shadowed": name in seen,
            })
            seen.add(name)
    return found


DOC_COMMENT = "///"             # 0.18.1: تعليق التوثيق فوق تعريف (كان «##»)


def doc_comment(code_lines, line):
    """تعليق التوثيق فوق تعريف: الأسطر المتتالية البادئة بـ /// قبله مباشرة."""
    doc = []
    index = line - 2
    while index >= 0 and code_lines[index].strip().startswith(DOC_COMMENT):
        doc.insert(0, code_lines[index].strip()[len(DOC_COMMENT):].strip())
        index -= 1
    return doc


def trailing_doc(code_lines, line):
    """توثيق في آخر سطر حقل أو عضو:  س عدد   /// وصفه  (0.20.3). التعليق العادي // ليس توثيقاً."""
    if not 1 <= line <= len(code_lines):
        return []
    text, index = code_lines[line - 1], 0
    while index < len(text):
        if text[index] in "\"'":
            quote, index = text[index], index + 1
            while index < len(text) and text[index] != quote:
                index += 2 if text[index] == "\\" else 1
        elif text.startswith(DOC_COMMENT, index):
            return [text[index + len(DOC_COMMENT):].strip()]
        elif text.startswith("//", index):
            return []
        index += 1
    return []


def type_text(texpr):
    """النوع كما يُكتب في المصدر، بعلامة «&» للمعامل المرجع وبالوحدة قبل الاسم. None لدالة لا ترجع شيئاً (0.20.3)."""
    if texpr is None or str(texpr) == "void":
        return None
    if not isinstance(texpr, TypeExpr):
        return str(texpr)
    if texpr.fallible:
        inner = texpr.args[0]
        if str(inner) == "void":
            text = "error?"
        elif getattr(inner, "fields", None):
            text = type_text(inner)[:-1] + ", error?)"
        else:
            text = f"({type_text(inner)}, error?)"
    elif texpr.fields is not None:
        text = "(" + ", ".join(f"{n} {type_text(a)}" for n, a in zip(texpr.fields, texpr.args)) + ")"
    elif texpr.optional:
        text = f"{type_text(texpr.args[0])}?"
    elif texpr.function:
        returns = type_text(texpr.args[-1])
        text = f"func({', '.join(type_text(a) for a in texpr.args[:-1])})" + (f" {returns}" if returns else "")
    else:
        text = f"{texpr.qualifier}." if texpr.qualifier else ""
        text += texpr.base
        if texpr.args:
            text += f"[{', '.join(str(a) if isinstance(a, int) else type_text(a) for a in texpr.args)}]"
    return ("&" if texpr.by_ref else "take " if texpr.take else "") + text


def usage_text(node):
    """اسم[ن](المعامل النوع, ...) بلا إرجاع."""
    generic = f"[{', '.join(node.type_params)}]" if getattr(node, "type_params", None) else ""
    return f"{node.name}{generic}({', '.join(f'{n} {type_text(t)}' for n, t in node.params)})"


def signature_text(node):
    returns = type_text(node.return_type)
    return f"func {usage_text(node)}" + (f" {returns}" if returns else "")


MODULE_INFO_VERSION = 2


def definitions(code):
    """تعريفات المستوى الأعلى في نص ملف سليم، بترتيب أسطرها: [{name، kind، line، pub}]."""
    kinds = {FuncDefNode: "function", ExternFuncNode: "function", StructDefNode: "struct", EnumDefNode: "enum", ConstAssignNode: "constant"}
    found = []
    for node in parse_code(code):
        public = bool(getattr(node, "pub", False))
        if isinstance(node, ErrorSetNode):
            found += [{"name": name, "kind": "error", "line": line, "pub": public} for name, line, _column in node.names]
        elif type(node) in kinds:
            name = getattr(node, "name", None) or getattr(node, "struct_name", None) or getattr(node, "var_name", None)
            found.append({"name": name, "kind": kinds[type(node)], "line": node.line, "pub": public})
    return found


def describe_module(target, base_dir):
    """
    وصف وحدة للمحرر (--list-module): دوالها وهياكلها وتعداداتها وثوابتها العلنية وأسماء أخطائها، بتواقيعها وتوثيقها.
    target: اسم وحدة (يُبحث عنه كما يبحث «استورد اسم» من ملف في base_dir) أو مسار ملف.
    """
    from .semantic_analyzer import SemanticAnalyzer
    from .language import TOOLS_CONTRACT_VERSION
    probe_path = os.path.join(base_dir, "description" + EXTENSION)
    is_path = target.endswith(EXTENSION) or os.sep in target or "/" in target
    probe = Loader(probe_path, "")
    probe_module = Module(probe_path, probe_path, "", is_main=True)
    located = probe.locate(probe_module, ImportNode(target[:-len(EXTENSION)] if target.endswith(EXTENSION) else target,
                                                    quoted=is_path, line=0, column=0))
    if located is None:
        raise CompilationFailed(probe.errors, probe.warnings)
    path, is_std = located
    with open(path, "rb") as f:
        code = f.read().decode("utf-8")
    program = load_program(path, code)
    module = program.main
    lines = code.splitlines()
    # الأنواع كما كُتبت: محمِّل الوحدات يبدّل أسماء الشجرة المحمَّلة، فالوصف من شجرة ثانية
    written = Module(path, path, code, is_main=True)
    written.nodes = parse_code(code)
    _collect_definitions(written)

    constant_types = {}
    analyzer = SemanticAnalyzer(code)
    analyzer.library = True
    try:
        analyzer.analyze_program(program)
    except (CompilerError, CompilationFailed):
        pass
    from .lang_types import type_to_source, ENUM_INFO
    scope = analyzer.contexts[module.key]["scope"] if module.key in analyzer.contexts else analyzer.root_scope
    for name in module.constants:
        entry = scope.symbols.get(name)
        if entry is not None:
            constant_types[name] = type_to_source(entry["type"])

    def documented(name, doc, line, **rest):
        return {"name": name, **rest, "summary": doc[0] if doc else "", "doc": doc, "line": line}

    def member_doc(line):
        return doc_comment(lines, line) or trailing_doc(lines, line)

    def public(table):
        return [(name, node) for name, node in table.items() if name not in written.private]

    functions = []
    for name, node in public(written.functions):
        functions.append(documented(
            name, doc_comment(lines, node.line), node.line, usage=usage_text(node),
            type_params=list(getattr(node, "type_params", ()) or ()),
            params=[{"name": pname, "type": type_text(ptype).removeprefix("&").removeprefix("take "), "ref": ptype.by_ref, "take": ptype.take}
                    for pname, ptype in node.params],
            returns=type_text(node.return_type), extern=isinstance(node, ExternFuncNode)))
    structs = []
    for name, node in public(written.structs):
        structs.append(documented(
            name, doc_comment(lines, node.line), node.line, type_params=list(node.type_params),
            fields=[documented(f.name, member_doc(f.line), f.line, type=type_text(f.type_expr),
                               has_default=f.default is not None) for f in node.fields]))
    enums = []
    for name, node in public(written.enums):
        values = ENUM_INFO.get(name, {}).get("values") or [None] * len(node.members)
        tagged = any(node.payloads)
        enums.append(documented(
            name, doc_comment(lines, node.line), node.line, type_params=list(node.type_params), tagged=tagged,
            width=None if tagged else type_text(node.width) or "i32",
            members=[documented(member, member_doc(line), line, value=None if tagged else value,
                                fields=[{"name": n, "type": type_text(t)} for n, t in payload])
                     for (member, line, _column), value, payload in zip(node.members, values, node.payloads)]))
    errors = [documented(name, member_doc(line), line)
              for node in written.nodes if isinstance(node, ErrorSetNode) and getattr(node, "pub", False) for name, line, _column in node.names]
    private = [{k: v for k, v in item.items() if k != "pub"} for item in definitions(code) if not item["pub"]]
    constants = []
    for name, node in public(written.constants):
        declared = type_text(node.expected_type) if node.expected_type else constant_types.get(name)
        constants.append(documented(name, doc_comment(lines, node.line), node.line, type=declared))
    return {
        "version": MODULE_INFO_VERSION, "contract": TOOLS_CONTRACT_VERSION,
        "module": module.name, "file": path, "standard": is_std,
        "functions": functions, "structs": structs, "enums": enums, "errors": errors, "constants": constants, "private": private,
    }
