# Meem 0.21.0: one owner, and automatic freeing

Memory is freed by itself, with no garbage collector, and a program that would use a value after it is gone does not compile.

## What is new

- **Every list and map has one owner**: a variable, a field or an item. It is freed when its owner ends or gets another value, with
  everything inside it. `free` is optional.
- **`b = a`** gives the list away at the last use of `a`, or makes `b` a name for reading. If one of them changes while the other is
  still in use, it is a compile error that says what to write: `copy(a)`, a change in its place, or `&`.
- **Pointers, slices, allocators and `extern` calls that take a text or a pointer are written inside `danger:`** (`E0604`).
- **`&` lends an item too**: `fill(&grid[0])`, `fill(&index[key])`.
- **`free` follows what is inside**, and `copy` takes tagged unions, and any value inside a generic function.
- The leak messages `E0471`, `E0472` and `E0473` are gone. `--strict-memory` is accepted and does nothing.

The rule: [handbook/language/08-memory.md](handbook/language/08-memory.md), with a linked list and a tree without pointers. What is
guaranteed and what is not: [handbook/language/15-safety.md](handbook/language/15-safety.md).

## This release breaks programs

A program that shares one list between two names and changes it, that reads a loop's variable after the loop, or that uses pointers or
allocators outside `danger` no longer compiles. `scripts/migrate_0_21.py` wraps the low-level functions in `danger` and lists every
other place with its fix; it never writes `copy` for you. The guide:
[handbook/migration/0.20-to-0.21.md](handbook/migration/0.20-to-0.21.md).

## Fixed

- `f(&p, g())` on a struct or an array changed a copy of `p`, and the change was lost.
- An assignment to an outer variable inside `case Enum.member(binding):` was lost.
- A tagged union whose member holds a struct or a `bool` could corrupt memory. One that holds a list of itself did not compile.
- `lib.Result[i64].done(5)`: explicit types on a qualified name, for an enum and a struct, with one type or more.
- `--symbols`: after `copy = copy(x)`, the call in `copy(copy)` was counted as a use of the variable.

## Known limits

- The check looks at one function at a time, so it refuses some correct programs. The way out is `copy`, or two statements.
- A file opened with `fs.open_read`, `fs.open_write` or `fs.open_append` keeps 32 bytes until the program ends.
- Inside `danger` nothing is proven. The tracker still catches mistakes there in a direct run.
