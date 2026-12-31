# my_compiler/builtin_signatures.py
"""
تواقيع المدمجات بصيغة اللغة نفسها (0.20.3، عقد الأدوات 4): أنواع المعاملات والإرجاع كما يكتبها البرنامج، لا وصفاً حراً.
لكل مدمجة صيغة أو أكثر. والصيغة سطر واحد يُحلَّل بـ parse_signature، ويقارنه tests/test_tools_contract.py بما يقبله المجمّع:

    find[T](items list[T], value T) i64?
      اسم[معاملات النوع](المعامل النوع, ...) الإرجاع          بلا إرجاع: لا ترجع شيئاً

وثلاث علامات لا تُكتب في اللغة، تصير في JSON حقولاً في المعامل:
    name type = _       اختياري        (optional)
    ...name T           يتكرر، ولكل واحد نوعه          (variadic)
    type name           يُكتب في موضعه نوع لا قيمة، وهو معامل النوع name      (kind: "type")
"""

import re

SIGNATURES = {
    "print": ["print[T](...values T)"],
    "char": ["char(code i64) char?"],
    "len": ["len(text str) i64", "len[T](items list[T]) i64", "len[K, V](table map[K, V]) i64",
            "len[T](items slice[T]) i64", "len[T, N](items array[T, N]) i64"],
    "append": ["append[T](items dynlist[T], value T)"],
    "read_line": ["read_line[T](...prompt T) str?"],
    "parse": ["parse[T](text str, type T) (T, error?)"],
    "wrapping_add": ["wrapping_add[T](a T, b T) T"],
    "wrapping_sub": ["wrapping_sub[T](a T, b T) T"],
    "wrapping_mul": ["wrapping_mul[T](a T, b T) T"],
    "wrapping": ["wrapping[A, B](value A, type B) B"],
    "str": ["str[T](value T, a allocator = _) str"],
    "remove": ["remove[K, V](table dynmap[K, V], key K) V", "remove[T](items dynlist[T], index i64) T"],
    "copy": ["copy[T](items list[T], a allocator = _) dynlist[T]", "copy[K, V](table map[K, V], a allocator = _) dynmap[K, V]",
             "copy[T](value T, a allocator = _) T"],
    "list_of": ["list_of[T](items list[T], a allocator) dynlist[T]"],
    "panic": ["panic(message str)"],
    "new": ["new[T](value T, a allocator = _) pointer[T]"],
    "deref": ["deref[T](p pointer[T]) T"],
    "free": ["free[T](p pointer[T], a allocator = _)", "free[T](items dynlist[T], a allocator = _)",
             "free[K, V](table dynmap[K, V], a allocator = _)", "free(text str, a allocator = _)",
             "free[T](items slice[T], a allocator = _)", "free(text c_str, a allocator = _)"],
    "split": ["split(text str, separator str, a allocator = _) list[str]"],
    "join": ["join(parts list[str], separator str, a allocator = _) str"],
    "replace": ["replace(text str, old str, new str, a allocator = _) str"],
    "upper": ["upper(text str, a allocator = _) str"],
    "lower": ["lower(text str, a allocator = _) str"],
    "concat": ["concat[T](...parts T, a allocator) str"],
    "sub": ["sub(text str, start i64, end i64 = _) str"],
    "range": ["range(end i64)", "range(start i64, end i64, step i64 = _)"],
    "arena": ["arena(parent allocator) allocator"],
    "tracker": ["tracker(parent allocator) allocator"],
    "fixed_buffer": ["fixed_buffer(buffer slice[byte]) allocator"],
    "reset": ["reset(a allocator)"],
    "alloc": ["alloc[T](type T, count i64, a allocator = _) slice[T]"],
    "try_alloc": ["try_alloc[T](type T, count i64, a allocator = _) (slice[T], error?)"],
    "alloc_raw": ["alloc_raw[T](type T, count i64, a allocator = _) pointer[T]"],
    "size_of": ["size_of[T](type T) i64"],
    "c_str": ["c_str(text str, a allocator = _) c_str"],
    "from_c_str": ["from_c_str(s c_str) str?"],
    "slice": ["slice[T](p pointer[T], length i64) slice[T]"],
    "raw_slice": ["raw_slice[T](p raw_pointer, type T, length i64) slice[T]"],
    "chunk": ["chunk[T](items slice[T], start i64, end i64) slice[T]"],
    "convert": ["convert[A, B](value A, type B) B"],
    "eof": ["eof() bool"],
    "message": ["message(e error, a allocator = _) str"],
    "errno": ["errno(e error) i64"],
    "error_name": ["error_name(e error) str"],
    "find": ["find(text str, part str) i64?", "find[T](items list[T], value T) i64?"],
    "contains": ["contains(text str, part str) bool", "contains[T](items list[T], value T) bool",
                 "contains[K, V](table map[K, V], key K) bool"],
    "trim": ["trim(text str) str"],
    "starts_with": ["starts_with(text str, prefix str) bool"],
    "ends_with": ["ends_with(text str, suffix str) bool"],
    "insert": ["insert[T](items dynlist[T], index i64, value T)"],
    "sort": ["sort[T](items dynlist[T])"],
    "sorted": ["sorted[T](items list[T]) list[T]"],
    "swap": ["swap[T](items dynlist[T], i i64, j i64)"],
    "sort_by": ["sort_by[T](items dynlist[T], before func(T, T) bool)"],
    "reverse": ["reverse[T](items dynlist[T])"],
    "reserve": ["reserve[T](items dynlist[T], count i64)", "reserve[K, V](items dynmap[K, V], count i64)"],
    "keys": ["keys[K, V](table map[K, V], a allocator = _) list[K]"],
    "values": ["values[K, V](table map[K, V], a allocator = _) list[V]"],
    "byte_len": ["byte_len(text str) i64"],
    "byte_at": ["byte_at(text str, index i64) i64"],
    "byte_slice": ["byte_slice(text str, start i64, end i64 = _) str"],
    "find_byte": ["find_byte(text str, part str, start i64 = _) i64?"],
    "bytes": ["bytes(text str, a allocator = _) slice[byte]"],
    "str_from_bytes": ["str_from_bytes(data slice[byte], a allocator = _) (str, error?)"],
}
for _name in ("i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "f32", "f64"):
    SIGNATURES[_name] = [f"{_name}[T](value T) {_name}"]

# ما يقيّد معامل النوع: لا يُكتب في اللغة، فيُذكر وصفاً ثابت القيم. وما ليس هنا يقبل كل نوع
CONSTRAINTS = {
    "parse": {"T": "number"}, "wrapping_add": {"T": "integer"}, "wrapping_sub": {"T": "integer"},
    "wrapping_mul": {"T": "integer"}, "wrapping": {"A": "integer", "B": "integer"}, "sort": {"T": "ordered"}, "sorted": {"T": "ordered"},
    "len": {"N": "size"}, "find": {"T": "comparable"}, "contains": {"T": "comparable"},
    "print": {"T": "printable"}, "read_line": {"T": "printable"}, "str": {"T": "scalar"}, "concat": {"T": "scalar"},
    "convert": {"A": "pointer", "B": "pointer"},
}
for _name in ("i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64", "f32", "f64"):
    CONSTRAINTS[_name] = {"T": "scalar"}

_HEAD = re.compile(r"(\w+)(?:\[([^\]]*)\])?\(")


def _split(text):
    """يقسم المعاملات بالفواصل التي ليست داخل أقواس."""
    parts, depth, start = [], 0, 0
    for index, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [p for p in parts if p]


def parse_signature(text):
    """توقيع مكتوب -> وصفه في JSON."""
    head = _HEAD.match(text)
    depth, end = 1, head.end()
    while depth:
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    name = head.group(1)
    type_params = [p.strip() for p in (head.group(2) or "").split(",") if p.strip()]
    params = []
    for part in _split(text[head.end():end - 1]):
        optional = part.endswith("= _")
        part = part.removesuffix("= _").strip()
        variadic = part.startswith("...")
        first, _, rest = part.removeprefix("...").partition(" ")
        is_type = first == "type"
        params.append({"name": first, "type": rest, "kind": "type" if is_type else "value",
                       "optional": optional, "variadic": variadic, "ref": False})
    returns = text[end:].strip() or None
    return {"label": label(name, params, returns), "params": params, "returns": returns,
            "type_params": [{"name": p, "constraint": CONSTRAINTS.get(name, {}).get(p)} for p in type_params]}


def label(name, params, returns):
    """الصيغة كما تُعرض: الاختياري بين قوسين مربعين، والمتكرر بـ«...»."""
    shown = ""
    for index, p in enumerate(params):
        text = p["type"] if p["kind"] == "type" else f"{p['name']} {p['type']}"
        text = f"{text}, ..." if p["variadic"] else text
        comma = ", " if index else ""
        shown += f"[{comma}{text}]" if p["optional"] else comma + text
    return f"{name}({shown})" + (f" {returns}" if returns else "")


def describe(name):
    return [parse_signature(text) for text in SIGNATURES[name]]
