# Meem 0.22.1: a safety release

**Update if you use 0.22.0.** It has faults that break its promise of safety in correct programs with no `danger`. They were found by writing
nine programs in it, and all of them are fixed here:

| In 0.22.0 | What happened |
|---|---|
| a map whose key is a struct, a tuple or an enum with a text in it | the map did not keep the text, and read it after it was freed. A built program gave wrong output with no message |
| one text held in 32768 places or more | the program crashed when they were freed: the counter was too small |
| `m[m["k"]] = v`, a key that is the text it replaces | the key was read after it was freed |
| a list of more than 2147483647 items | it wrote outside its memory. Now it is a runtime error |
| `==` between two enums with a text in a field | it compared where the texts are, so equal values could be unequal |
| a name in a module that is also a name in `main` | a function passed as a value, a builtin or a type inside the module could become the one of `main`, with no message; and a variable in the module could be refused because of a function in `main` |
| `func ==` written in a module for its own type | it was ignored, and the derived comparison was used |
| `os.args`, `os.env` and `fs.list_dir` | gave a `str` that is not UTF-8. Now the first two end the program with a runtime error, and a file name has the mark U+FFFD in the place of each byte that is not text |

The tests did not see them because no generated program had such keys, so many holders of one text, or more than one file. A new generator
makes all three, and its 500 programs run in the gate.

Correct programs that were refused now compile: `f[0]` after `if f != nil:`, an error set in both branches of an `if`, a check for `nil` in a
branch whose sibling sets the variable, and an enum in a module whose fields have types of that module.

**Binary files need no `danger`**: `fs.read_file_bytes(path)`, `fs.write_file_bytes(path, bytes)`, `fs.read_bytes(r, count)` and `fs.write_bytes(w, bytes)`
work with `dynlist[byte]`. `fs.read_file_bytes` used to give a slice.

**The syntax is not frozen yet.** This release also has the changes to it that were decided so far. Most programs written for 0.22.0 compile unchanged. `meem migrate` keeps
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

## Known limits

- An error value loses its message when 64 newer errors are made, and keeps its name. After about 65,000 newer ones it may print the message
  of one of them. Copy a message you need for long: `text = message(err)`.

## What is left before the freeze

It is listed in [syntax-freeze.md](syntax-freeze.md) (in Arabic).
