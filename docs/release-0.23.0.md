# Meem 0.23.0: the last changes to the syntax

This release breaks programs written for 0.22, and `meem migrate main.me` rewrites them:
[migrating from 0.22 to 0.23](handbook/migration/0.22-to-0.23.md).

| | 0.22 | 0.23 |
|---|---|---|
| return an error as it is | `x, err = f()`, `if err != nil:`, `return err` | `x = try f()` |
| handle it here | `x, err = f()`, `if err != nil:` and a block | `x = f() iferr:` and a block with the error in `err` |
| success | `return value, nil`, and `return nil` for no value | `return value`, and `return` |
| several values | `return (a, b)` | `return a, b` |
| a new error with a text | `return error.Bad from err with "line", n` | `return error.Bad("line " + str(n) + ": " + message(err))` |
| what a file shows | everything but `private` | what has `pub` before it |
| parameters of one type | `func f(a str, b str)` | `func f(a, b str)` |
| builtins that change a list | `swap(&q, 0, 1)` | `swap(q, 0, 1)` |
| a member of a generic enum | `return Result[i64, str].ok(5)` | `return Result.ok(5)` |
| a field of a local struct | `return copy(parser.items)` | `return parser.items` |

**A failed call leaves no zero behind.** The block of `iferr:` leaves the function or the loop, or gives every name on the left a value, and the compiler checks every path.

**An error keeps its text.** The texts used to live in a store of 64, so an old error lost its text, and a long one was cut at 256 bytes. Now the text belongs to the error, and goes when the
last holder of the error goes.

**`parse` is strict.** A number is digits 0-9 with an optional `-`: no spaces, no `+` and no Arabic digits. This changes what a program accepts with no compile error, so look at
each call: `parse(trim(text), i64)` takes the spaces off.

**The syntax is not frozen yet.** This is the form proposed for the freeze, and [the page of the freeze](syntax-freeze.md) lists it with what waits until later.

## What it costs

One program with the two forms, built by 0.22.1 and by 0.23.0 (user time on one machine, the middle of three to five runs):

| 300 million rounds, unless it says otherwise | 0.22.1, `if` | 0.23.0, `try` and `iferr:` |
|---|---|---|
| calls that nearly always succeed, through three functions | 3.70 s | 3.65 s |
| calls that fail six times in seven, with no text | 1.16 s | 1.27 s |
| 10 million calls that fail six times in seven, with a text built each time | 0.43 s | 1.84 s |

When a call succeeds, `try` and `iferr:` are the call, one comparison and one jump, as the `if` was. A failure with a text costs more than it did: the text is now made as a value of its own and
kept, under 0.2 microseconds for each.
