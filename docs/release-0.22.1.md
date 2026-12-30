# Meem 0.22.1: the last changes before the freeze

This release makes the last changes to the syntax before it is frozen. Most programs written for 0.22.0 compile unchanged. `meem migrate` keeps
the output of the ones that write several values: [migrating from 0.22.0 to 0.22.1](handbook/migration/0.22-to-0.22.1.md).

| | 0.22.0 | 0.22.1 |
|---|---|---|
| `remove(q, i)` on a `dynlist` | gave nothing | gives the item, with no copy, as it does for a `dynmap` |
| `message(err)` | `str?` | `str`: an error with no message gives its name |
| `fs.write`, `fs.write_line`, `read_line`, and `with` | nothing between the values | a space, as in `print` |
| a member with no fields of a generic enum | could not be written | `return Box.empty`, or `Box[i64].empty` |

- **One mistake, one error.** When the line that defines a variable fails, the lines that use it are no longer reported. Before, a wrong
  function name in `n, err = parse_float(text)` gave an error at every use of `n` and `err` too.
- **`meem migrate file.me`** rewrites a program written for 0.21 or 0.22.0. It keeps the original in `file.me.bak`, writes nothing unless the
  result compiles, and prints what is left for you. Before, the converter was only in the repository.
- A variable with the name of a function of the file stays an error (`E0476`).

## Fixed

- A container as a default value in a generic struct (`items dynlist[T] = dynlist[T]()`) stopped the compiler with an internal error.

- The descriptions of `dynlist` and `dynmap` in `meem --list-keywords` still told you to write `closure free(q)`. Nothing needs it.
- Five examples of the builtins' page were refused by the compiler. A test now compiles every one of them.
- The C library linked into built programs is musl 1.2.5-r4, which fixes CVE-2026-107891 in `regcomp`.

## What is left before the freeze

It is listed in [syntax-freeze.md](syntax-freeze.md) (in Arabic).
