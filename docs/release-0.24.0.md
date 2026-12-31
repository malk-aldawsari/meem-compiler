# Meem 0.24.0: the easy way is the fast way

Small additions, and a faster `meem build`. Nothing to migrate: programs written for 0.23 work as they are, with one exception at the end. No word is newly reserved.

## A map with its values

```
loop name, count in stock:
    print(name, count)
```

The value is read in its place: no second search, no copy. It is for reading, and the map does not change while the loop goes over it.

## A part of a list, with no copy

```
print(total(q[1:3]))            // a function that takes list[i64]
loop word in words[1:]:         // a loop
last_two = copy(q[len(q) - 2:]) // and a list of your own
```

`q[a:b]`, `q[a:]` and `q[:b]` work on a `list`, a `dynlist` and an `array`. A part is read where it is: it has no name, and is not stored or returned. The compiler refuses a change of the list while
its part is read, and the ends are checked when the program runs.

## An array that starts at zero

```
counts array[i64, 256]
loop i in range(byte_len(text)):
    counts[byte_at(text, i)] += 1
```

For numbers, `byte` and `bool`, and for a struct whose fields are all of these.

## Room for what is coming

`reserve(q, n)` makes room for `n` items in a `dynlist` or a `dynmap`. The length does not change.

## Your file comes first

`import json` takes `json.me` beside your program, even when the standard library has a module with that name. The standard modules import each other and never a file of yours. **This is the one change
in behaviour:** a program that has a file with the name of a standard module, and imports that name, now gets its own file.

## A faster built program

The default build is one static file. It was slower than a `--dynamic` one, for two reasons that were measured: `sort` called the C library's `qsort`, and the C library's allocator was slow with many
small pieces. Now sorting is Meem's own, and the file carries the allocator [mimalloc](https://github.com/microsoft/mimalloc) (MIT). It costs about 95 KB in each file. It is still one file that runs on
any x86-64 Linux.

Nine programs of a few hundred lines each, with the default build. The middle of several runs, on one machine:

| Default build, seconds | 0.23.0 | 0.24.0 | memory, MB, before and after |
|---|---|---|---|
| `csvreport` | 4.14 | 0.88 | 0.9, 8.2 |
| `inventory` | 1.79 | 1.47 | 18.2, 22.0 |
| `invoice` | 2.23 | 1.13 | 0.6, 4.2 |
| `kvstore` | 1.93 | 1.35 | 56.5, 53.2 |
| `loganalyzer` | 1.65 | 0.75 | 1.9, 7.5 |
| `router` | 1.13 | 0.75 | 64.7, 79.2 |
| `rules` | 1.06 | 0.69 | 0.7, 6.2 |
| `scheduler` | 2.58 | 1.66 | 123.8, 102.1 |
| `search` | 1.06 | 0.58 | 30.5, 36.2 |
| `search-batch` | 1.65 | 0.81 | 29.4, 36.2 |

To check a program with Valgrind, build it with `--dynamic`: that file uses the system's allocator, and Valgrind sees every block. [How to check memory](build.md) lists the three ways.

**The syntax is not frozen yet.** [The page of the freeze](syntax-freeze.md) lists the form proposed for it.
