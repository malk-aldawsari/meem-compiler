# Meem 0.21.2: a safety release

**If you use 0.21.0 or 0.21.1, please update.** Two holes let a program touch memory it no longer owned, with no `danger` in it. The
syntax does not change.

## The two holes

**1. Writing to a loop variable or a `match` binding damaged the original.** In 0.21.0 and 0.21.1:

```
q = ["one" + str(1), "two" + str(2)]
loop w in q:
    w += "!"            // freed the text that is still in q
print(q)
```

`meem run` stopped with an error (`E0430`), but a file made with `meem build` has no tracker: it crashed, or printed damaged text. The same
happened with `w = ...`, with `f(&w)`, with a text field of a struct (`w.name += "!"`), with a list or a map given a new value (`w = [...]`),
and with the names in `case box.label(w):`.

Now such a name takes a copy of its own in every round, and the original never changes. A name that is only read is not copied, as before.

**2. `--fast` removed the bounds check.** With `--fast`, an index out of bounds read or wrote outside the list, silently or with a crash. The
documents said so, but no option should take memory safety away outside `danger`. The check now stays: a bad index is the same runtime error
in every mode, and `--fast` only lets numbers wrap. `unchecked` inside `danger` still skips the check at one place.

## Found while testing the first one

The random program generator now writes to these names too, and every program it makes is also built and run as a file. It found more of the
same kind, all present in 0.21.1:

| The program | Now |
|---|---|
| `a = v`, then `loop w in a:` whose body gives `v` a new value while `v` is used later | `E0588`: take a copy |
| a list that moves to another owner inside a loop over it, while its item is still used | `E0593` |
| `w = ...` after the loop that used the name `w` | correct: a new variable |
| the same name for a number in one `case` and a text or a list in another, then written to | correct |
| a list bound by `match` and lent with `&w` | `E0595`: change it in its place |

So a program that 0.21.1 accepted may be refused now, with the fix in the message.

One correct shape that was refused is accepted now: the same binding name in two `match` blocks, when the first value changes between them.

## What --fast costs now

Built files, median of 15 runs, against `--fast` of 0.21.1:

| Program | 0.21.1 `--fast` | 0.21.2 `--fast` | |
|---|---|---|---|
| counting loop | 0.474 s | 0.473 s | same |
| Fibonacci | 0.461 | 0.463 | same |
| n-body (many list indexes) | 0.175 | 0.266 | **1.52×** |
| sieve | 0.210 | 0.217 | 1.03× |
| building a text | 0.109 | 0.109 | same |
| map of a million keys | 0.249 | 0.247 | same |
| many small values | 0.038 | 0.039 | same (within noise) |

A program made of indexing, like n-body, now runs with `--fast` as it does without it. Where a measured loop needs the check gone, write
`unchecked` inside `danger` at that place.

