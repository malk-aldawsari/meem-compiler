#!/usr/bin/env python3
# my_compiler/scripts/migrate_0_23.py
"""
محوّل برامج ميم من 0.22 إلى 0.23 (docs/handbook/migration/0.22-to-0.23.md).

    python scripts/migrate_0_23.py <ملف أو مجلد> ...  [--check]

  * private تُحذف. وفي ملف بلا func main() كل تعريف كان يراه المستورد يُسبق بـpub.
  * x, err = f() ثم if err != nil: return err        تصير   x = try f()
    x, err = f() ثم if err != nil: كتلة              تصير   x = f() iferr: ثم الكتلة نفسها، والخطأ فيها err
    ومثلهما بلا قيمة (err = f())، ومع if err == nil: ... else:، ومع match err: الذي له case nil:. وreturn f() تصير return try f().
  * return x, nil تصير return x، وreturn nil في دالة ترجع error? وحدها تُحذف آخرها وتصير return قبله، وreturn (a, b) تصير return a, b.
  * error.X from e with "a", b    تصير   error.X("a " + str(b) + ": " + message(e))
  * append(&q, ...) وswap(&q, ...) وأخواتهما بلا &.

وما لا مقابل له واحد يُترك كما كُتب ويُطبع بسطره: خطأ يُفحص مع شرط آخر (if err != nil or x < 0)، أو يُقرأ بعد فحصه، أو كتلة تكمل بعد الفشل وقيمة الاسم
فيها كانت صفراً ليس له كتابة هنا. ‎--check‎ يطبع ولا يكتب. ورمز الخروج 1 إن بقي ما يحتاج قراراً.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("MEEM_LANG_ROOT") or os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from my_compiler.ast_nodes import (                                          # noqa: E402
    ASTNode, TypeExpr, AssignNode, AugAssignNode, BinaryOpNode, CallExprNode, ConstAssignNode, DestructureNode, EnumDefNode, ErrorContextNode, ErrorSetNode,
    ErrorValueNode, ExternFuncNode, FuncCallNode, FuncDefNode, GetFieldNode, IfNode, ImportNode, NoneNode, ReturnNode, StringNode, StructDefNode,
    SwitchNode, UnsafeBlockNode, VarNode, BreakNode, ContinueNode, WhileNode, ForInNode, TryNode, IfErrNode, DeferNode, UnaryOpNode, TupleNode,
)
from my_compiler.builtin_funcs import BUILTINS                                # noqa: E402
from my_compiler.diagnostics import CompilationFailed, CompilerError          # noqa: E402
from my_compiler.lexer import tokenize                                        # noqa: E402
from my_compiler.modules import stdlib_dir                                    # noqa: E402
from my_compiler.parser import Parser                                         # noqa: E402
from my_compiler.scripts import migrate_0_22 as base                          # noqa: E402

CHANGE_IN_PLACE = ("append", "insert", "sort", "sort_by", "reverse", "remove", "swap", "free")
DEFINITION = re.compile(r"(?:danger\s+)?(?:func|struct|cstruct|enum|const|extern|errors)\b")
ZERO = {"i64": "0", "i8": "0", "i16": "0", "i32": "0", "u8": "0", "u16": "0", "u32": "0", "u64": "0", "byte": "0", "f64": "0.0", "f32": "0.0", "str": '""',
        "bool": "false"}
EXITS = (ReturnNode, BreakNode, ContinueNode)
NORETURN = ("panic", "exit")


def parse(text):
    """شجرة برنامج من 0.22 أو من 0.23 أو من خليطهما."""
    parser = Parser(tokenize(text), text)
    parser.legacy = True
    return parser.parse_program()


def walk(node):
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(reversed(n))
        elif isinstance(n, ASTNode) and not isinstance(n, TypeExpr):
            yield n
            stack.extend(v for v in vars(n).values() if isinstance(v, (ASTNode, list, tuple)))


def reads(node, name):
    return [n for n in walk(node) if isinstance(n, VarNode) and n.name == name]


def leaves(stmts):
    """هل تخرج الكتلة على كل طريق؟"""
    for s in stmts or []:
        if isinstance(s, EXITS) or isinstance(s, FuncCallNode) and s.name in NORETURN and (s.name == "panic" or s.qualifier == "os"):
            return True
        if isinstance(s, UnsafeBlockNode) and leaves(s.body):
            return True
        if isinstance(s, IfNode) and s.else_body and leaves(s.body) and leaves(s.else_body if isinstance(s.else_body, list) else [s.else_body]):
            return True
        if isinstance(s, SwitchNode) and covers(s) and all(leaves(c.body) for c in s.cases):
            return True
    return False


def gives(stmts, name):
    """هل تُسند الكتلة الاسم على كل طريق يصل آخرها؟"""
    for s in stmts or []:
        if isinstance(s, AssignNode) and s.var_name == name or isinstance(s, (DestructureNode, IfErrNode)) and any(t[0] == name for t in s.targets):
            return True
        if isinstance(s, UnsafeBlockNode) and gives(s.body, name):
            return True
        if isinstance(s, IfNode) and s.else_body:
            other = s.else_body if isinstance(s.else_body, list) else [s.else_body]
            if (gives(s.body, name) or leaves(s.body)) and (gives(other, name) or leaves(other)):
                return True
        if isinstance(s, SwitchNode) and covers(s) and all(gives(c.body, name) or leaves(c.body) for c in s.cases):
            return True
    return False


def covers(s):
    """match لها فرع افتراضي، أو على خطأ (تذكر كل أسمائه، وإلا لم تُترجم)."""
    return any(c.is_default or any(isinstance(p, ErrorValueNode) for p in c.patterns) for c in s.cases)


def nil_check(cond, name):
    """'!=' أو '==' لـ «name != nil» وحدها، وإلا None."""
    if isinstance(cond, BinaryOpNode) and cond.op in ("==", "!=") and isinstance(cond.left, VarNode) and cond.left.name == name \
            and isinstance(cond.right, NoneNode):
        return cond.op
    return None


class Functions:
    """ما قد يفشل من الدوال: تواقيع الملف وما يستورده، والمدمجات."""

    def __init__(self, path, nodes):
        self.here = {n.name: n.return_type for n in nodes if isinstance(n, (FuncDefNode, ExternFuncNode))}
        self.enums = {n.name for n in nodes if isinstance(n, EnumDefNode)}
        self.modules, folder = {}, os.path.dirname(os.path.abspath(path))
        for n in nodes:
            if not isinstance(n, ImportNode):
                continue
            target = n.target if n.target.endswith(".me") else n.target + ".me"
            places = [os.path.join(folder, target)] + ([] if n.quoted else [os.path.join(folder, "libraries", target)])
            if not n.quoted and os.path.isfile(os.path.join(stdlib_dir(), target)):
                places = [os.path.join(stdlib_dir(), target)]
            for place in places:
                try:
                    text = base.OVERLAYS.get(os.path.realpath(place))
                    if text is None:
                        with open(place, encoding="utf-8") as f:
                            text = f.read()
                    found = parse(text)
                except (OSError, UnicodeDecodeError, CompilationFailed, CompilerError):
                    continue
                self.modules[n.alias or os.path.basename(n.target)] = {d.name: d.return_type for d in found if isinstance(d, (FuncDefNode, ExternFuncNode))}
                break

    def result(self, call, func=None):
        """(هل قد يفشل؟، نوع القيمة TypeExpr أو نص أو None)؛ وNone إن لم تُعرف الدالة."""
        if isinstance(call, CallExprNode):
            callee = call.callee
            if isinstance(callee, GetFieldNode):            # x.f()
                for table in [self.here] + list(self.modules.values()):
                    if callee.field_name in table:
                        return self.split(table[callee.field_name])
            return None
        if call.qualifier == "fs" and call.name == "close":     # صيغتان: close(Reader) بلا خطأ، وclose(Writer) error? وهي وحدها تُرجَع وتُسند
            return True, "void"
        if call.qualifier is not None:
            table = self.modules.get(call.qualifier)
            if table is None:
                table = next((t for t in [self.here] + list(self.modules.values()) if call.name in t), None)
            return self.split(table[call.name]) if table is not None and call.name in table else None
        for name, texpr in func.params if func is not None and call.qualifier is None else ():      # معامل نوعه func(...)
            if name == call.name and getattr(texpr, "function", False):
                return self.split(texpr.args[-1])
        if call.name in self.here:
            return self.split(self.here[call.name])
        if call.name == "parse" and len(call.args) == 2:
            return True, getattr(call.args[1], "name", None)
        if call.name in ("str_from_bytes", "try_alloc"):
            return True, "str" if call.name == "str_from_bytes" else None
        if call.name in self.enums:
            return True, None
        return (False, None) if call.name in BUILTINS else None

    @staticmethod
    def split(texpr):
        if not getattr(texpr, "fallible", False):
            return False, texpr
        return True, texpr.args[0]


class Converter:
    def __init__(self, path, text):
        self.path, self.lines = path, text.split("\n")
        self.notes = {}             # سطر من الآخر -> ما يُقال (والأسطر فوقه تتغير، وتحته لا)
        self.done = set()

    def note(self, line, why):
        self.notes[len(self.lines) - line] = (why, line)            # وما فوقه لم يتغير بعد، فالسطر سطر الأصل

    # ---------------------------------------------------------------- الأسطر

    def indent(self, k):
        return len(self.lines[k]) - len(self.lines[k].lstrip())

    def block_end(self, header):
        """أول سطر (من 0) بعد كتلة تبدأ بعد السطر header."""
        depth, k, end = self.indent(header), header + 1, header + 1
        while k < len(self.lines):
            if self.lines[k].strip():
                if self.indent(k) <= depth:
                    break
                end = k + 1
            k += 1
        return end

    def rename(self, first, last, old, new):
        """اسم المتغير old يصير new في الأسطر [first، last)."""
        if old == new:
            return
        text = "\n".join(self.lines[first:last])
        try:
            toks = base.tokens_of(text)
        except CompilerError:
            return
        for i in range(len(toks) - 1, -1, -1):
            t, at = toks[i]
            if t.type == "IDENT" and t.value == old and not (i and toks[i - 1][0].value == ".") and text.startswith(old, at):
                text = text[:at] + new + text[at + len(old):]
        self.lines[first:last] = text.split("\n")

    # ---------------------------------------------------------------- النداءات

    def run(self):
        for _round in range(5000):
            text = "\n".join(self.lines)
            nodes = parse(text)
            functions = Functions(self.path, nodes)
            if not self.one(nodes, functions):
                return text, nodes, functions
        raise RuntimeError("migrate_0_23: لم ينته")

    def one(self, nodes, functions):
        """يحوّل موضعاً واحداً، من آخر الملف إلى أوله. يرجع هل غيّر شيئاً."""
        found = []
        for func in nodes:
            if not isinstance(func, FuncDefNode):
                continue
            for owner in walk(func):
                for body in [v for v in vars(owner).values() if isinstance(v, list) and v and isinstance(v[0], ASTNode)] if not isinstance(owner, DeferNode) else []:
                    for k, s in enumerate(body):
                        found.append((getattr(s, "line", 0), func, body, k, s))
        for line, func, body, k, s in sorted(found, key=lambda x: -x[0]):
            key = (len(self.lines) - line, type(s).__name__)
            if key in self.done:
                continue
            if self.statement(func, body, k, s, functions):
                return True
            self.done.add(key)
        return False

    def statement(self, func, body, k, s, functions):
        if isinstance(s, ReturnNode) and isinstance(s.value_expr, (FuncCallNode, CallExprNode)) and s.error_expr is None:
            known = functions.result(s.value_expr, func)
            if known is not None and known[0]:
                self.lines[s.line - 1] = re.sub(r"^(.*?\breturn\s+)(?!try\b)", r"\1try ", self.lines[s.line - 1], count=1)
                return True
            return False
        if isinstance(s, DestructureNode):
            names, call = [t[0] for t in s.targets], s.value_expr
        elif isinstance(s, AssignNode):
            names, call = [s.var_name], s.value_expr
        else:
            return False
        if not isinstance(call, (FuncCallNode, CallExprNode)) or names == ["_"]:
            return False
        known = functions.result(call, func)
        after = body[k + 1] if k + 1 < len(body) else None
        if known is None:                   # دالة لا يُعرف توقيعها (قيمة func): يدلّ عليها ما بعدها
            guess = len(names) > 1 and isinstance(after, (IfNode, SwitchNode)) and reads(getattr(after, "condition", None) or getattr(after, "expr", None), names[-1])
            if not guess:
                return False
            known = (True, None)
        if not known[0]:
            return False
        value_t = known[1]
        void = str(value_t) == "void"
        if (len(names) > 1) == void and value_t is not None:
            return False                    # ليست الصيغة القديمة، أو خطأ في الأصل
        *values, error = names
        return self.call(func, body, k, s, call, values, error, value_t, after)

    # ---------------------------------------------------------------- نداء وفحصه

    def call(self, func, body, k, s, call, values, error, value_t, after):
        first = s.line - 1
        limit = after.line - 1 if after is not None else self.block_end(first) if self.indent(first) else first + 1
        end = self.call_end(first, limit)
        keep = [v for v in values if v != "_"]
        left = ", ".join(values) + " = " if keep else "_ = " if values else ""
        if error == "_":
            return self.dropped(func, first, end, values, keep, left, value_t)
        others = [r for r in reads(func.body, error) if not self.covered(func, r, error)]
        near = self.region(body, k, s, error)
        check = near[0] if near else None
        if check == "if" and nil_check(near[1].condition, error) == "==" and not near[1].else_body and leaves(near[1].body) and leaves(body[k + 2:]):
            inside = {id(r) for r in reads(body[k + 2:], error)}            # if err == nil: return، ومعالجته إلى آخر الكتلة
            others = [r for r in others if id(r) not in inside]
        if any(self.reached(func, s, r, error) for r in others) or check is None:
            why = "the error is read away from its check" if check is not None else "the error is checked together with something else, or later"
            self.note(s.line, f"{why}: write  try  or  iferr:  by hand")
            return False
        kind, node = near
        if kind == "return":                # err = f()  ثم  return err
            if values and isinstance(node.value_expr, VarNode):      # _, err = f()  ثم  return err: القيمة لا مكان لها في الإرجاع
                if not (isinstance(func.return_type, TypeExpr) and str(func.return_type.args[0] if func.return_type.args else "") == "void"):
                    self.note(s.line, "the value is dropped and the error returned: write  try  or  iferr:  by hand")
                    return False
                pad = self.lines[first][:self.indent(first)]
                self.lines[node.line - 1] = pad + "return nil"
                self.lines[first] = self.with_try(first, "_ = ")
                return True
            self.lines[first] = self.with_try(first, left, "return ")
            del self.lines[node.line - 1]
            return True
        head = node.line - 1
        if kind == "match":
            return self.match(s, node, first, end, head, left, keep, error, value_t)
        op = nil_check(node.condition, error)
        inline = self.inline(head)
        stop = head + 1 if inline else self.block_end(head)
        other = node.else_body if isinstance(node.else_body, list) else [node.else_body] if node.else_body else []
        if op == "!=" and not other:
            if self.passes(node.body, error):
                self.lines[first] = self.with_try(first, left)
                del self.lines[head:stop]
                return True
            if not self.settled(node.body, keep, value_t, s):
                return False
            missing = [v for v in keep if not leaves(node.body) and not gives(node.body, v)]
            block = [inline] if inline else self.lines[head + 1:stop]
            pad = " " * (self.indent(first) + 4)
            block = [pad + inline] if inline else block
            # الاسم كان صفراً قبل الكتلة: يُكتب أولها إن ذكرته، فلا يمحو ما أعطته بعض طرقها
            told = [v for v in missing if reads(node.body, v) or any(isinstance(n, (AssignNode, AugAssignNode)) and v in (
                getattr(n, "var_name", None), getattr(getattr(n, "target", None), "name", None)) for n in walk(node.body))]
            zero = lambda v: f"{pad}{v} = {ZERO[str(value_t)]}"                 # noqa: E731
            block = [zero(v) for v in told] + block + [zero(v) for v in missing if v not in told]
            self.place(first, end, head, stop, left, block, error)
            return True
        if other and not inline and not isinstance(node.else_body, IfNode) and not (len(other) == 1 and isinstance(other[0], IfNode) and "elif" in self.lines[other[0].line - 1]):
            split = next((j for j in range(stop, len(self.lines)) if self.lines[j].strip()), None)
            if split is None or self.indent(split) != self.indent(head) or not re.match(r"\s*else\s*:\s*$", self.lines[split]):
                self.note(s.line, "the check has a shape this tool does not change: write  try  or  iferr:  by hand")
                return False
            finish = self.block_end(split)
            good, bad = (self.lines[head + 1:stop], self.lines[split + 1:finish]) if op == "==" else (self.lines[split + 1:finish], self.lines[head + 1:stop])
            bad_nodes = other if op == "==" else node.body
            if not leaves(bad_nodes):
                way = self.way_out(func, node)
                if way is None:
                    self.note(s.line, "both branches of the check go on: write  iferr:  by hand")
                    return False
                bad = bad + [" " * (self.indent(first) + 4) + way]
            good = [line[4:] if line.strip() else line for line in good]
            self.place(first, end, head, finish, left, bad, error, tail=good)
            return True
        if op == "==" and not other and not inline:
            rest = body[k + 2:]
            pad = " " * 4
            good = [line[4:] if line.strip() else line for line in self.lines[head + 1:stop]]
            if rest and leaves(node.body) and leaves(rest):         # if err == nil: return 0، ثم معالجة الخطأ إلى آخر الكتلة
                finish = self.body_end(stop, self.indent(first))
                block = [pad + line if line.strip() else line for line in self.lines[stop:finish]]
                self.place(first, end, head, finish, left, block, error, tail=good)
                return True
            way = self.way_out(func, node) if not rest else None
            if way:                                                 # if err == nil: عمل، وهو آخر ما في الدورة
                self.place(first, end, head, stop, left, [" " * (self.indent(first) + 4) + way], error, tail=good)
                return True
        self.note(s.line, "the check has a shape this tool does not change: write  try  or  iferr:  by hand")
        return False

    def body_end(self, k, depth):
        """أول سطر بعد k مسافته أقل من depth."""
        end = k
        while k < len(self.lines) and (not self.lines[k].strip() or self.indent(k) >= depth):
            k += 1
            if self.lines[k - 1].strip():
                end = k
        return end

    def way_out(self, func, stmt):
        """skip أو return إن كانت الجملة آخر ما في الدورة أو الدالة (فالخروج منها لا يفوّت شيئاً)، وإلا None."""
        def last(body, word):
            if not body:
                return None
            end = body[-1]
            if end is stmt:
                return word
            if isinstance(end, IfNode):
                other = end.else_body if isinstance(end.else_body, list) else [end.else_body] if end.else_body else []
                return last(end.body, word) or last(other, word)
            if isinstance(end, UnsafeBlockNode):
                return last(end.body, word)
            if isinstance(end, SwitchNode):
                return next((w for w in (last(c.body, word) for c in end.cases) if w), None)
            return None
        for n in walk(func):
            if isinstance(n, (WhileNode, ForInNode)) and (found := last(n.body, "skip")):
                return found
        return last(func.body, "return") if func.return_type is None or str(func.return_type) == "void" else None

    def call_end(self, first, limit):
        """آخر سطر من جملة النداء (قد يمتد بين أقواسه)."""
        depth, k = 0, first
        while k < limit:
            depth += len(re.findall(r"[(\[{]", self.bare(self.lines[k]))) - len(re.findall(r"[)\]}]", self.bare(self.lines[k])))
            if depth <= 0:
                return k
            k += 1
        return first

    @staticmethod
    def bare(line):
        """السطر بلا نصوصه وتعليقه."""
        return re.sub(r"//.*", "", re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line))

    def inline(self, head):
        """ما بعد نقطتي «if ...:» على سطرها، أو نص فارغ."""
        line, bare = self.lines[head], self.bare(self.lines[head])
        depth = 0
        for at, ch in enumerate(line):
            depth += ch in "([{"
            depth -= ch in ")]}"
            if ch == ":" and depth == 0:
                rest = line[at + 1:].strip()
                return "" if rest.startswith("//") else rest
        return "" if bare else ""

    def with_try(self, first, left, prefix=""):
        line = self.lines[first]
        pad = line[:self.indent(first)]
        rest = line.strip()
        call = rest[rest.index("=") + 1:].strip()
        return f"{pad}{prefix}{left if not prefix else ''}try {call}"

    def place(self, first, end, head, stop, left, block, error, tail=()):
        """x = f() iferr: ثم الكتلة. وما بين النداء وفحصه (تعليق أو سطر فارغ) يبقى قبله."""
        line = self.lines[first]
        pad = line[:self.indent(first)]
        rest = line.strip()
        call = rest[rest.index("=") + 1:].strip()
        comment = ""
        if first == end:
            cut = re.search(r"\s*//.*$", self.bare(call))
            at = self.comment_at(call)
            if at is not None:
                call, comment = call[:at].rstrip(), "    " + call[at:]
            head_lines = [f"{pad}{left}{call} iferr:{comment}"]
        else:
            head_lines = [f"{pad}{left}{call}"] + self.lines[first + 1:end] + [self.lines[end].rstrip() + " iferr:"]
        between = [x for x in self.lines[end + 1:head] if x.strip()]
        self.lines[first:stop] = between + head_lines + list(block) + list(tail)
        start = first + len(between) + len(head_lines)
        self.rename(start, start + len(block), error, "err")

    @staticmethod
    def comment_at(code):
        quote = None
        for at, ch in enumerate(code):
            if quote:
                if ch == quote and code[at - 1] != "\\":
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif code.startswith("//", at):
                return at
        return None

    def passes(self, body, error):
        """هل كل ما في الكتلة «return err»؟"""
        if len(body) != 1 or not isinstance(body[0], ReturnNode):
            return False
        value = body[0].value_expr
        last = value.elements[-1] if isinstance(value, TupleNode) else value
        return isinstance(last, VarNode) and last.name == error

    def settled(self, body, keep, value_t, s):
        """هل يُعرف ما يكون في كل اسم بعد الكتلة؟"""
        if leaves(body):
            return True
        for v in keep:
            if not gives(body, v) and str(value_t) not in ZERO:
                self.note(s.line, f"after a failure the program goes on, and '{v}' was a zero value: give it a value inside  iferr:")
                return False
        return True

    def dropped(self, func, first, end, values, keep, left, value_t):
        """x, _ = f(): الخطأ مهمل، والقيمة عند الفشل صفر نوعها."""
        if not keep:
            self.lines[first] = self.lines[first].replace(", ".join(values + ["_"]), "_", 1)
            return True
        if len(values) != 1 or str(value_t) not in ZERO:
            self.note(first + 1, f"the error is dropped, and '{keep[0]}' was a zero value when the call fails: give it a value inside  iferr:")
            return False
        pad = " " * (self.indent(first) + 4)
        self.place(first, end, end + 1, end + 1, left, [f"{pad}{keep[0]} = {ZERO[str(value_t)]}"], "_none_")
        return True

    def match(self, s, node, first, end, head, left, keep, error, value_t):
        """match err: فيه case nil:. النجاح بعد الكتلة، والبقية match err فيها."""
        stop = self.block_end(head)
        cases = []
        for case in node.cases:
            at = case.line - 1
            cases.append((case, at, self.block_end(at)))
        nil = [c for c in cases if len(c[0].patterns) == 1 and isinstance(c[0].patterns[0], NoneNode)]
        rest = [c for c in cases if c not in nil]
        if len(nil) != 1 or not rest or not all(leaves(c[0].body) for c in rest) and (keep or nil[0][0].body and not self.empty(nil[0][0].body)):
            self.note(s.line, "the 'match' on the error goes on after a failure: write  iferr:  by hand")
            return False
        good = self.lines[nil[0][1] + 1:nil[0][2]]
        good = [line[8:] if line.strip() else line for line in good] if not self.empty(nil[0][0].body) else []
        if self.inline(nil[0][1]):
            good = [" " * self.indent(head) + self.inline(nil[0][1])] if not self.empty(nil[0][0].body) else []
        pad = "    "
        block = [pad + self.lines[head]] + [pad + line if line.strip() else line for c in rest for line in self.lines[c[1]:c[2]]]
        self.place(first, end, head, stop, left, block, error, tail=good)
        return True

    @staticmethod
    def empty(body):
        return not body

    # ---------------------------------------------------------------- أين يُقرأ الخطأ

    def region(self, body, k, s, error):
        """الجملة التي تفحصه بعد ندائه مباشرة: ("if"|"match"|"return"، عقدتها)، أو None."""
        after = body[k + 1] if k + 1 < len(body) else None
        if isinstance(after, IfNode) and nil_check(after.condition, error):
            return "if", after
        if isinstance(after, SwitchNode) and isinstance(after.expr, VarNode) and after.expr.name == error:
            return "match", after
        if isinstance(after, ReturnNode):
            given = after.value_expr.elements if isinstance(after.value_expr, TupleNode) else [after.value_expr]
            taken = [t[0] for t in s.targets] if isinstance(s, DestructureNode) else [error]
            names = [v.name if isinstance(v, VarNode) else None for v in given]
            if names == [error] or names == taken:          # x, err = f() ثم return x, err: الناتج كما هو
                return "return", after
        return None

    def covered(self, func, read, error):
        """هل القراءة داخل فحص يلي نداءً أعطى الخطأ، أو في كتلة iferr: كُتبت قبلها؟"""
        if error == "err" and any(r is read for n in walk(func) if isinstance(n, IfErrNode) for r in walk(n.body)):
            return True
        for owner in walk(func):
            for body in [v for v in vars(owner).values() if isinstance(v, list)]:
                for k, s in enumerate(body):
                    if isinstance(s, (DestructureNode, AssignNode)):
                        last = s.targets[-1][0] if isinstance(s, DestructureNode) else s.var_name
                        if last == error and (near := self.region(body, k, s, error)) and any(r is read for r in walk(near[1])):
                            return True
        return False

    def reached(self, func, s, read, error):
        """قراءة لا يغطيها فحص، ولا يسبقها إسناد آخر للاسم أقرب من s: هذا خطؤها."""
        writes = sorted(n.line for n in walk(func.body) if isinstance(n, AssignNode) and n.var_name == error
                        or isinstance(n, DestructureNode) and any(t[0] == error for t in n.targets))
        before = [line for line in writes if line <= read.line]
        return (before[-1] if before else writes[-1]) == s.line     # وما فات من هذا لا يُترجم بعدُ: الاسم لم يعد متغيراً


# ------------------------------------------------------------------ return

def returns(text):
    """(النص، [(سطر، ما لا يحوّله)]). القيمة وحدها نجاح، والخطأ وحده فشل، والصف بلا أقواس."""
    toks, edits, left = base.tokens_of(text), [], []
    starts = {(t.line, t.column): i for i, (t, _at) in enumerate(toks)}
    lines = text.split("\n")
    for func in parse(text):
        if not isinstance(func, FuncDefNode):
            continue
        rt = func.return_type
        fails = getattr(rt, "fallible", False)
        inner = rt.args[0] if fails else rt
        void = inner is None or str(inner) == "void"
        fields = len(inner.args) if getattr(inner, "fields", None) is not None else 1
        handled = {id(n) for x in walk(func) if isinstance(x, IfErrNode) for n in walk(x.body)}
        for node in walk(func):
            if not isinstance(node, ReturnNode) or node.value_expr is None or (node.line, node.column) not in starts:
                continue
            k, depth, spans = starts[node.line, node.column] + 1, 0, []
            start = toks[k][1]
            while k < len(toks):
                t, at = toks[k]
                symbol = t.type in ("OP", "PUNCT")
                if depth == 0 and (t.type in ("NEWLINE", "DEDENT") or symbol and t.value == ","):
                    spans.append((start, at))
                    if t.type != "PUNCT" or t.value != ",":
                        break
                    start = toks[k + 1][1]
                depth += (symbol and t.value in ("(", "[", "{")) - (symbol and t.value in (")", "]", "}"))
                k += 1
            else:
                spans.append((start, len(text)))
            spans = [(a, a + len(Converter.no_comment(text[a:b]))) for a, b in spans]
            values = list(node.value_expr.elements) if node.multi else [node.value_expr]
            if len(values) != len(spans):
                continue
            if fails and void and len(values) == 1 and isinstance(values[0], NoneNode):
                line = lines[node.line - 1]
                begin = text.rfind("\n", 0, spans[0][0]) + 1
                if func.body[-1] is node and len(func.body) > 1 and line.strip() == "return nil":
                    edits.append((begin, begin + len(line) + 1, ""))        # آخر الدالة: تنتهي وحدها
                else:
                    edits.append((spans[0][0] - 1, spans[0][1], ""))
                continue
            whole = len(values) == 2 and isinstance(values[0], TupleNode) and len(values[0].elements) == fields \
                and getattr(inner.args[0], "fields", None) is None if fields > 1 else False         # return (a, b), nil
            if fails and node.multi and (whole or len(values) == fields + 1) and not void:
                if isinstance(values[-1], NoneNode):
                    edits.append((spans[-2][1], spans[-1][1], ""))
                    values, spans = values[:-1], spans[:-1]
                elif isinstance(values[-1], ErrorValueNode) or id(node) in handled and isinstance(values[-1], VarNode) and values[-1].name == "err":
                    if any(isinstance(n, (FuncCallNode, CallExprNode)) for v in values[:-1] for n in walk(v)):
                        left.append((node.line, "a value is made and returned with an error: a function that fails returns its error alone"))
                    else:
                        edits.append((spans[0][0], spans[-1][0], ""))
                    continue
                else:
                    left.append((node.line, "this returns a value and an error that may be nil: return the value when it worked, and the error when it failed"))
                    continue
            if len(values) == 1 and isinstance(values[0], TupleNode):       # return (a, b)
                a, b = spans[0]
                if text[a] == "(" and text[b - 1] == ")":
                    edits += [(a, a + 1, ""), (b - 1, b, "")]
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    return text, left


# ------------------------------------------------------------------ error.X from e with ...

def text_piece(node, source, func):
    """قطعة من نص الخطأ: النص كما هو، وغيره في str()."""
    if isinstance(node, StringNode) or isinstance(node, FuncCallNode) and node.name in ("str", "message", "error_name", "join", "trim", "sub", "upper", "lower", "replace"):
        return source
    if isinstance(node, BinaryOpNode) and node.op == "+" and (is_text(node.left, func) or is_text(node.right, func)):
        return source
    return source if is_text(node, func) else f"str({source})"


def is_text(node, func):
    if isinstance(node, StringNode) or isinstance(node, FuncCallNode) and node.name in ("str", "message", "error_name", "join", "trim", "sub", "upper", "lower", "replace"):
        return True
    if isinstance(node, BinaryOpNode):
        return node.op == "+" and (is_text(node.left, func) or is_text(node.right, func))
    return isinstance(node, VarNode) and func is not None and any(n == node.name and str(t) == "str" for n, t in func.params)


def contexts(text, spaced=True):
    """error.X from e with a, b ← error.X("a " + str(b) + ": " + message(e))"""
    while True:
        nodes = parse(text)
        every = [(n, f) for f in nodes for n in walk(f) if isinstance(n, ErrorContextNode)]
        found = [x for x in every if isinstance(x[0].expr, ErrorValueNode)]
        if not found:
            return text, [(n.line, "this error is not written error.Name here, so its new text has no place: write  return error.Name(\"text\")") for n, _f in every]
        node, func = max(found, key=lambda x: (x[0].line, x[0].column))
        func = func if isinstance(func, FuncDefNode) else None
        toks = base.tokens_of(text)
        word = next(i for i, (t, _at) in enumerate(toks) if (t.line, t.column) == (node.line, node.column))
        spans, k = {"from": None, "with": []}, word
        while k < len(toks) and toks[k][0].value in ("from", "with") and toks[k][0].type == "IDENT":
            kind, depth, start, k = toks[k][0].value, 0, toks[k + 1][1], k + 1
            while k < len(toks):
                t, at = toks[k]
                symbol = t.type in ("OP", "PUNCT")
                over = t.type in ("NEWLINE", "DEDENT") or symbol and t.value in (")", "]", "}") or t.type == "IDENT" and t.value == "with" and kind == "from"
                if depth == 0 and (over or symbol and t.value == "," and kind == "with"):
                    (spans["with"].append((start, at)) if kind == "with" else spans.__setitem__("from", (start, at)))
                    if over:
                        break
                    start = toks[k + 1][1]
                if symbol and t.value in ("(", "[", "{"):
                    depth += 1
                elif symbol and t.value in (")", "]", "}"):
                    depth -= 1
                k += 1
            else:
                (spans["with"].append((start, len(text))) if kind == "with" else spans.__setitem__("from", (start, len(text))))
        stop = max([b for _a, b in spans["with"]] + ([spans["from"][1]] if spans["from"] else []))
        cut = lambda a, b: Converter.no_comment(text[a:b])                      # noqa: E731
        pieces = [text_piece(v, cut(a, b), func) for v, (a, b) in zip(node.values, spans["with"])]
        joined = []
        for i, piece in enumerate(pieces):                      # 0.22.1: بين كل قيمتين مسافة
            joined += [piece] if i == 0 or not spaced else ['" "', piece]
        if spans["from"]:
            cause = cut(*spans["from"])
            joined += (['": "'] if joined else []) + [f"message({cause})"]
        out = []
        for piece in joined:
            if out and base.text_literal(out[-1]) and base.text_literal(piece):
                out[-1] = out[-1][:-1] + piece[1:]
            else:
                out.append(piece)
        head = text[:toks[word][1]].rstrip()
        tail = text[stop:]
        comment = re.search(r"[ \t]*//[^\n]*$", text[spans["with"][-1][0] if spans["with"] else spans["from"][0]:stop].rstrip("\n"))
        gap = comment.group(0) if comment and Converter.comment_at(text[spans["with"][-1][0] if spans["with"] else spans["from"][0]:stop]) is not None else ""
        text = f"{head}({' + '.join(out)}){gap}{tail}"


Converter.no_comment = staticmethod(lambda code: code[:Converter.comment_at(code)].strip() if Converter.comment_at(code) is not None else code.strip())


# ------------------------------------------------------------------ pub و&

def visibility(text, library):
    """private تُحذف؛ وما كان بلا private في ملف مكتبة يُسبق بـpub."""
    lines = text.split("\n")
    nodes = parse(text)
    notes = []
    shown = {}
    for n in nodes:
        if isinstance(n, (FuncDefNode, ExternFuncNode, StructDefNode, EnumDefNode, ConstAssignNode, ErrorSetNode)):
            shown[n.line] = (n, not getattr(n, "private", False))
    hidden_types = {getattr(n, "struct_name", None) or getattr(n, "name", None): n for n, public in shown.values()
                    if not public and isinstance(n, (StructDefNode, EnumDefNode))}
    changed = library
    while changed:                      # توقيع pub يذكر نوعاً خاصاً: كان يُقبل، فالنوع pub
        changed = False
        for n, public in list(shown.values()):
            if not public:
                continue
            types = [t for _n, t in getattr(n, "params", ())] + [getattr(n, "return_type", None), getattr(n, "expected_type", None)] \
                + [f.type_expr for f in getattr(n, "fields", ())] + [t for p in getattr(n, "payloads", ()) for _n, t in p or []]
            stack = [t for t in types if isinstance(t, TypeExpr)]
            while stack:
                t = stack.pop()
                stack += [a for a in t.args if isinstance(a, TypeExpr)]
                other = hidden_types.pop(t.base, None)
                if other is not None:
                    shown[other.line] = (other, True)
                    notes.append((other.line, f"'{t.base}' was private and a public definition names it, so it is 'pub' now"))
                    changed = True
    for line, (n, public) in shown.items():
        at = lines[line - 1]
        bare = re.sub(r"^private\s+", "", at)
        lines[line - 1] = "pub " + bare if library and public and DEFINITION.match(bare) else bare
    return "\n".join(lines), notes


def in_place(text):
    """append(&q, 1) ← append(q, 1)"""
    toks = base.tokens_of(text)
    own = set(re.findall(r"\bfunc[ \t]+(\w+)", text))             # دالة للمبرمج باسم مدمجة تبقى بـ&
    for i in range(len(toks) - 3, -1, -1):
        t = toks[i][0]
        if t.type == "IDENT" and t.value in CHANGE_IN_PLACE and t.value not in own and toks[i + 1][0].value == "(" and toks[i + 2][0].value == "&" \
                and not (i and toks[i - 1][0].value in (".", "func")):
            at = toks[i + 2][1]
            text = text[:at] + text[at + 1:]
    return text


def grouped(text):
    """func f(a str, b str) ← func f(a, b str): نوع واحد لمعاملات متتالية."""
    toks = base.tokens_of(text)
    cuts = []
    for i, (t, _at) in enumerate(toks):
        if t.type != "IDENT" or t.value != "func" or i + 2 >= len(toks) or toks[i + 1][0].type != "IDENT":
            continue
        if any(x.value == "extern" for x, _a in toks[max(0, i - 3):i]):
            continue
        k = i + 2
        if toks[k][0].value == "[":
            while toks[k][0].value != "]":
                k += 1
            k += 1
        if toks[k][0].value != "(":
            continue
        depth, k, params, start = 0, k + 1, [], k + 1
        while True:
            v = toks[k][0].value if toks[k][0].type in ("OP", "PUNCT") else None
            if depth == 0 and v in (",", ")"):
                params.append((start, k))
                start = k + 1
                if v == ")":
                    break
            depth += (v in ("(", "[", "{")) - (v in (")", "]", "}"))
            k += 1
        shown = [[toks[j][0].value for j in range(a + 1, b)] for a, b in params]
        for (a, b), mine, following in zip(params, shown, shown[1:]):
            if mine and mine == following and toks[a][0].line == toks[b + 1][0].line:
                cuts.append((toks[a][1] + len(toks[a][0].value), toks[b][1]))
    for a, b in reversed(cuts):
        text = text[:a] + text[b:]
    return text


def plain_text(path, text):
    """error.X(str(name)) ← error.X(name) حين يكون name نصاً: الأنواع من المحلل، بعد أن يصح البرنامج."""
    if "str(" not in text:
        return text
    _errors, program = base.analyzed(path, text)
    if program is None:
        return text
    spots, other = set(), set()

    def visit(node, inside):
        stack = [(node, inside)]
        while stack:
            n, inside = stack.pop()
            if isinstance(n, (list, tuple)):
                stack.extend((x, inside) for x in n)
            elif isinstance(n, dict):
                stack.extend((x, inside) for x in n.values())
            elif isinstance(n, ASTNode) and not isinstance(n, TypeExpr):
                if inside and isinstance(n, FuncCallNode) and n.name == "str" and len(n.args) == 1:
                    (spots if getattr(n.args[0], "sem_type", None) == "str" else other).add((n.line, n.column))
                deeper = inside or isinstance(n, ErrorValueNode)
                stack.extend((v, deeper) for v in list(vars(n).values()) if isinstance(v, (ASTNode, list, tuple, dict)))
    visit(program.main.nodes, False)
    toks = base.tokens_of(text)
    for i in range(len(toks) - 1, -1, -1):
        t, at = toks[i]
        if (t.line, t.column) in spots - other and t.value == "str" and toks[i + 1][0].value == "(":
            depth, k = 1, i + 2
            while depth:
                depth += (toks[k][0].value in ("(", "[", "{")) - (toks[k][0].value in (")", "]", "}")) if toks[k][0].type in ("OP", "PUNCT") else 0
                k += 1
            text = text[:at] + text[toks[i + 2][1]:toks[k - 1][1]] + text[toks[k - 1][1] + 1:]
    return text


PARSE_NOTE = "parse is strict since 0.23.0: no spaces, no '+', and digits 0-9 alone. if this text may have spaces round it, write parse(trim(...), ...)"


def parse_calls(text):
    """أسطر نداء parse: تغيّر ما تقبله بلا خطأ ترجمة."""
    toks = base.tokens_of(text)
    lines = [t.line for i, (t, _at) in enumerate(toks[:-1]) if t.type == "IDENT" and t.value == "parse" and toks[i + 1][0].value == "("
             and not (i and toks[i - 1][0].value in (".", "func")) and toks[min(i + 2, len(toks) - 1)][0].value != "trim"]
    return sorted(set(lines))


# ------------------------------------------------------------------ الملفات

def convert(path, text, broken=False, spaced=True):
    """(النص المحوَّل، [ما بقي]، [(سطر، ملاحظة)]). ما بقي: CompilerError بموضعه. broken: مقتطف في صفحة، لا ملف يُستورد."""
    lines = text.split("\n")
    if broken and not any(re.match(r"(?:private |danger |pub )*(?:func|struct|cstruct|enum|extern|errors)\b", line) for line in lines) \
            and any(line and not line[0].isspace() and not line.startswith(("//", "import", "const")) for line in lines):
        # جمل بلا دالة حولها: تُحوَّل كأنها جسم دالة
        top = next((k for k, line in enumerate(lines) if line and not line.startswith(("//", "import", "errors:", " "))), 0)
        head, lines = "\n".join(lines[:top] + ["func main() error?:"]) + "\n", lines[top:]
        new, left, notes = convert(path, head + "\n".join("    " + line if line.strip() else line for line in lines), spaced=spaced)
        body = new[len(head):].split("\n")
        return ("\n".join(head.split("\n")[:-2] + [line[4:] if line.strip() else line for line in body]), left, notes) if new.startswith(head) else (text, left, notes)
    try:
        parse(text)
    except (CompilationFailed, CompilerError) as e:
        return text, list(getattr(e, "errors", None) or [e]), []
    original = text
    library = not broken and not re.search(r"^func main\(", text, re.M)
    converter = Converter(path, text)
    text, _nodes, _functions = converter.run()
    total = len(converter.lines)
    left = []
    for from_end, (why, original) in sorted(converter.notes.items(), reverse=True):
        left.append(CompilerError(why, total - from_end, 1, text))
        left[-1].original = original
    text, others = contexts(text, spaced)
    left += [CompilerError(why, line, 1, text) for line, why in others]
    text, others = returns(text)
    left += [CompilerError(why, line, 1, text) for line, why in others]
    text = grouped(in_place(text))
    text, notes = visibility(text, library and not re.search(r"^pub\s", text, re.M))
    text = plain_text(path, text)
    if text != original:
        notes = notes + [(line, PARSE_NOTE) for line in parse_calls(text)]
    return text, left, notes


if __name__ == "__main__":
    sys.exit(base.main(sys.argv[1:], convert, __doc__))
