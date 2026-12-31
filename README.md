# Meem

**A simple, statically typed systems language with low-level control.**

Meem compiles ahead of time to native code through LLVM. Memory is
freed by itself, with no garbage collector: a list that changes has one owner, and
the compiler refuses a program that would use one after it is gone. Errors are
ordinary return values that the compiler makes you check, and there is one way to
write each thing: one loop, one entry point, no hidden control flow.

- Website: **[meemlang.org](https://meemlang.org)**
- Editor: **[Meem for VS Code](https://github.com/Malk-Aldawsari/meem-vscode)** — highlighting, a run button, and it installs the compiler for you
- Downloads: **[releases](https://github.com/Malk-Aldawsari/meem-compiler/releases/latest)**

## Install

Linux x86-64, glibc 2.35 or newer. The release archive is self-contained: it
needs no Python, no LLVM and no C compiler.

```sh
V=0.23.0
curl -LO https://github.com/Malk-Aldawsari/meem-compiler/releases/download/v$V/meem-$V-linux-x86_64.tar.xz
curl -LO https://github.com/Malk-Aldawsari/meem-compiler/releases/download/v$V/meem-$V-linux-x86_64.tar.xz.sha256
sha256sum -c meem-$V-linux-x86_64.tar.xz.sha256
tar -xJf meem-$V-linux-x86_64.tar.xz
export PATH="$PWD/meem-$V-linux-x86_64:$PATH"
meem --self-test
```

To run the compiler from source instead, see [From source](#from-source).

## Your first program

Save this as `hello.me`. A program starts at `main`:

```
func greet(name str):
    print("Hello,", name + "!")

func main():
    greet("world")
```

```sh
meem run hello.me              # compile and run
meem build hello.me -o hello   # a standalone executable
```

A function that returns a value writes its type after the brackets, as in
`func add(a i64, b i64) i64:`.

## Errors are values

A function that may fail returns its value and an `error?`. A call of it says what
happens then: `try` returns the error to the caller, `iferr:` handles it here, and
`_ =` drops it. A call with none of them is a compile error, so none goes unnoticed.

```
errors:
    Empty

func average(q list[i64]) (i64, error?):
    if len(q) == 0:
        return error.Empty
    total = 0
    loop n in q:
        total += n
    return total / len(q), nil

func percent(part i64, q list[i64]) (i64, error?):
    whole = try average(q)
    return part * 100 / whole, nil

func main():
    result = average([4, 8, 9]) iferr:
        print("failed:", err)
        return
    print("average:", result)

    share = percent(5, []) iferr:
        share = 0
    print("share:", share)

    _ = parse("five", i64) iferr:
        print(err)
```

```
average: 7
share: 0
InvalidFormat: 'five' is not a number
```

## One loop

`loop` is the only loop: over a range, over a collection, while a condition
holds, or until `stop`.

```
// parameters are read-only; & lets a function change the caller's variable
func double_all(q &dynlist[i64]):
    loop i in range(len(q)):
        q[i] *= 2

func main():
    q = dynlist(1, 2, 3)     // [1, 2, 3] is a list that never changes
    double_all(&q)
    loop item in q:
        print(item)

    n = 10
    loop n > 0:
        n -= 4
    print("n:", n)

    loop:
        n += 1
        if n == 1:
            stop
    print("n:", n)
```

```
2
4
6
n: -2
n: 1
```

## Documentation

- [Website and guides](https://meemlang.org)
- [Reference handbook](docs/handbook/README.md) — the source of truth for the language
- [What is guaranteed about memory, and what is not](docs/handbook/language/15-safety.md)
- [Migrating from 0.22.0 to 0.22.1](docs/handbook/migration/0.22-to-0.22.1.md): the last changes to the syntax before it is frozen
- [Migrating from 0.21 to 0.22](docs/handbook/migration/0.21-to-0.22.md), with a converter that rewrites what has one answer and points at the rest
- [Changelog](CHANGELOG.md), [command line](docs/cli.md), and the [contract for editors and tools](docs/handbook/tools/contract-4.md)

## Example programs

[examples/apps](examples/apps/) holds three complete programs of 370 to 560 lines, with no `danger` in them: a JSON reader and
printer, a task list for the terminal, and a small game.

## From source

The compiler is written in Python and needs **Python 3.10+** and
**llvmlite 0.49+**.

```sh
git clone https://github.com/Malk-Aldawsari/meem-compiler.git
cd meem-compiler
python3 -m venv .venv
. .venv/bin/activate
pip install .
meem --self-test
```

`meem build` from a source install produces a dynamically linked executable. For
static executables fetch the bundled linker and musl first:
`scripts/fetch-toolchain.sh` ([docs/build.md](docs/build.md)).

The repository *is* the `my_compiler` package, so to work on the compiler or run
its tests, clone it under that name and stay in the directory above it:

```sh
git clone https://github.com/Malk-Aldawsari/meem-compiler.git my_compiler
python3 -m venv .venv
. .venv/bin/activate
pip install "llvmlite>=0.49"
python -m my_compiler run my_compiler/examples/memory/2_append.me
python -m my_compiler.tests                   # the whole suite
```

## License

Apache License 2.0 — see [LICENSE](LICENSE) and [NOTICE](NOTICE).

The Meem name and logo are trademarks of Malk Aldawsari and are not licensed by
the Apache License; see [TRADEMARKS.md](TRADEMARKS.md). Third-party components
that ship inside a release archive are listed in
[THIRD_PARTY.md](THIRD_PARTY.md).

Contact and permission requests: meemlang@outlook.sa
