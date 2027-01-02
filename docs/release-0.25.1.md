# Meem 0.25.1: a safety release

<!-- meem:safety -->
<!-- meem:compatible -->

**Affected: every release from 0.22.0 to 0.25.0. Everyone who uses one of them needs this update.** No syntax changed, and every program for 0.25.0 is a program for 0.25.1. **Build your programs again with it**: a file that was built with an
older release still has the mistake in it.

## What was wrong

Adding to a list an item of the same list could store garbage, with no message:

```
struct Point:
    x i64
    y i64

func main():
    points = dynlist(Point(1, 2))
    loop i in range(8):
        append(points, points[i])
    print(points[8])            // Point { x: 1, y: 2 }, and until 0.25.0 numbers that nobody wrote
```

A list that is full moves to a larger place. The old place was given back first, and the item was read from it after that. So the wrong value came only on the turns where the list grew.

It happened when the item is a struct, an array, a tuple or an enum member with fields, **and there is no text, list or map anywhere in it**. It did not matter where the list was: in a variable, in a field (`append(w.points, w.points[0])`),
or lent with `&`. Numbers alone, texts, and items with a text or a list in them were right.

The same kind of mistake was in a comparison whose right side changes the left: `q[0] == remove(q, 0)`, `m[k] == remove(m, k)` and `p == changed(&p)` looked at the left side after the change. They answer for what it was before.

## How to see whether it touched you

Look for `append(` with an item of the same list in it, as in `append(q, q[len(q) - 1])`. `x = q[i]` on a line before and then `append(q, x)` was always right.

## What was checked

Every function that moves memory was given an item of its own container (`append`, `insert`, `remove`, `swap`, `reserve`, `m[k] = m[j]`, and the library's stack, queue and slots), for sixteen types of item and for every place a container can
be in, and under AddressSanitizer. Only `append` and the comparison were wrong. These programs, and random ones like them, are part of the tests from now on. The random ones find the mistake in 0.25.0.
