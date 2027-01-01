# Meem 0.25.0: the last release before the freeze

Every form of 0.24 is still a form of 0.25. **Four things that worked mean something else now**, and [the migration page](handbook/migration/0.24-to-0.25.md) has them in a table:

- `-x` of `0.0` is `-0.0`, as IEEE 754 says.
- `parse(text, f64)` refuses `nan` and `inf`.
- A text keeps the zero character when it is built, printed and written to a file.
- A line that ends with `:` and has no indented block below it is an error. Its next line was taken as its body, with no message.

`meem migrate main.me` points at the lines to look at.

## A function that takes a value over

```
func add(units &dynlist[Unit], unit take Unit):
    append(units, unit)

add(&units, ann)            // 'ann' moves, and nothing is copied. using it below is a compile error
add(&units, Unit("new"))
```

A parameter was always lent, so a container of your own had to copy what was put into it. `take` is a word only before the type of a parameter: a function or a variable may still have the name.

## Links that know when their thing is gone

`collections.Slots[T]` keeps things that come and go and gives a handle for each. Once a thing is taken out its handle gives `nil` for ever, even when another thing sits in its place.
[Lesson 14](handbook/learn/README.md#14-links-to-things-that-go-away) shows the mistake that a plain number makes here.

## Smaller things

- `loop i, x in q` gives the place and the item, for a list, an array and a part of them.
- A loop over `world.shots` locks that field and not the whole `world`: `world.lost += 1` is fine inside it.
- An array of numbers in a struct may be left out and starts at zero: `Reading()`.
- `units(name, unit str)` in an enum, and its types may be defined below it.
- A large struct that a function only reads is not copied for the call. A million calls with an `array[i64, 2048]` in it went from 0.26 to 0.002 seconds.

## What the check accepts is built

A struct that held itself in an optional field crashed the compiler, and `--check` had said "no errors". Now it is an error that says what to write in its place. An enum with a struct in it works inside a tuple. Random
nested types are tested before every release, so that the check and the build agree.

One syntax error no longer brings others that are not there, and an error inside a module of yours is shown at its own line.

## Measured

A million calls of a function that reads one number out of a struct with an `array[i64, 2048]`: 0.26 s before, 0.002 s now.

Fifteen programs of a few hundred lines each take the time they took with 0.24, within what the machine varies. `bank` writes `copy` 10 times and not 14, since a function takes what it keeps. `game` is about a
tenth slower with `collections.Slots` than with the handles it had of its own: the library keeps the living things together, so a handle is looked up in one step more.

The programs are in [bench/programs](https://github.com/Malk-Aldawsari/meem-compiler/tree/v0.25.0/bench/programs), fifteen of them, with one script that builds and measures them.

**The syntax is not frozen yet.** [The page of the freeze](syntax-freeze.md) lists the form proposed for it.
