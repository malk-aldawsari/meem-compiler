# Meem 0.22.0: lists that never change, lists that do, and a settled syntax

This release settles two things before the syntax is frozen: how a program says that a list changes, and six points that got in the way
while three real programs were written. **It breaks programs written for 0.21.** A converter rewrites what has one answer:
[migrating from 0.21 to 0.22](handbook/migration/0.21-to-0.22.md).

## Lists and maps

```
names = ["Ali", "Mona"]          // a list: it never changes, and any number of names may hold it
marks = dynlist(17, 19)          // a dynlist: it changes and grows, and it has one owner
append(marks, 20)
kept = marks                     // the list moves to 'kept'; using 'marks' now is a compile error
```

- `dynmap("a": 1)` is the map that changes, and `{"a": 1}` the one that does not. Empty ones name their types: `dynlist[str]()`.
- Returning a `dynlist` from a function of type `list[T]` finishes it, with no copy.
- **Memory is freed by itself**, on every path: at the end of the owner, on an early `return`, on an error, and when a new value is given.
  `free(x)` is there only to give a large value back sooner. The three example programs have none.
- **Still refused when the program is compiled:** using a value after `free` or after it moved, on any path that may happen; freeing twice;
  freeing what is not yours; changing a list while a loop goes over it.
- **Tuples need no names:** `t = (1, "a")`, `t[0]`, `a, b = t`, `==`, `<`, and as a key of a map.
- New: `sorted(q)`, `swap(&q, i, j)`.

What is promised and what is not is one page: [what Meem guarantees about memory](handbook/language/15-safety.md).

## The syntax

| | Before | Now |
|---|---|---|
| imports | `import path`, then `join(a, b)` | `path.join(a, b)`, always |
| a check for `nil` | in a block of its own, on a variable | also in the same condition, and on a field: `if t.due != nil and t.due < day:` |
| passing a result on | four lines | `return f(x)` |
| `print(a, b)` | nothing between the values | a space |
| not | `!ready` | `not ready` |
| a character from its number | none | `char(code)`, which gives `char?` |

## Fixed

- A `loop x in q:` kept treating a variable as checked for `nil` even when its body set it to `nil` for the next round.
- Writing to a field of an optional struct after `if p != nil:` changed a copy, and the change was lost.
- Lending such a value with `&` to a function that takes the plain type did not compile.
- Everything fixed in 0.21.2 is here too, and so is its bounds check under `--fast`.

## Speed

Against 0.21.2, six of the seven benchmarks are the same. The seventh, many small texts moving between lists, is 7% slower. The JSON program is
15% faster and uses a third less memory. The table is in [design-memory-3.md](design-memory-3.md) (in Arabic).

## Known limits

- A member with no fields of a generic enum (`Box.empty` in `enum Box[T]`) cannot be written yet. This is not new.
- `fs.write`, `fs.write_line` and `read_line` still join their values with nothing between, unlike `print`.
