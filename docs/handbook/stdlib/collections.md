# The module `collections`

**Generated** from the doc comments in `stdlib/collections.me` (`meem --list-module collections --json`). It is imported with
`import collections`, and its functions are called `collections.fn(...)`. A longer explanation is in [../../stdlib.md](../../stdlib.md).

## `stack_of`

`func stack_of[T](items list[T]) Stack[T]`

A stack from items (and for an empty one:  collections.stack_of(dynlist[i64]())  with its type written).
The item type is inferred from the list, so it is not written explicitly. The stack holds a copy.

```meem
import collections

func main():
    print(collections.stack_len(collections.stack_of([1, 2, 3])))
```

```output
3
```

## `queue_of`

`func queue_of[T](items list[T]) Queue[T]`

A queue from a copy of items, the first of them the front of the queue.

```meem
import collections

func main():
    print(collections.queue_len(collections.queue_of([1, 2])))
```

```output
2
```

## `set_of`

`func set_of[T](items list[T]) Set[T]`

A set from the items of a list (a repeat is merged). It requires that T be hashable.

```meem
import collections

func main():
    print(collections.set_len(collections.set_of([3, 1, 3])))
```

```output
2
```

## `push`

`func push[T](s &Stack[T], item take T)`

Puts `item` on top of the stack, which owns it from here on.
usage: s = collections.stack_of([1])  then  collections.push(&s, 2)  and its top becomes 2

## `pop`

`func pop[T](s &Stack[T]) T?`

Takes the top of the stack and returns it, or nil when the stack is empty.
usage: s = collections.stack_of([1, 2])  then  collections.pop(&s)  gives 2  (nil when it is empty)

## `top`

`func top[T](s Stack[T]) T?`

The top of the stack without taking it, or nil.

```meem
import collections

func main():
    print(collections.top(collections.stack_of([1, 2, 3])))
```

```output
3
```

## `stack_len`

`func stack_len[T](s Stack[T]) i64`

How many items the stack holds.

```meem
import collections

func main():
    print(collections.stack_len(collections.stack_of([5])))
```

```output
1
```

## `push_back`

`func push_back[T](q &Queue[T], item take T)`

Puts `item` at the back of the queue, which owns it from here on.
usage: q = collections.queue_of([1])  then  collections.push_back(&q, 2)  and its back becomes 2

## `pop_front`

`func pop_front[T](q &Queue[T]) T?`

Takes the front of the queue and returns it, or nil when the queue is empty.
usage: q = collections.queue_of([1, 2])  then  collections.pop_front(&q)  gives 1  (nil when it is empty)

## `queue_len`

`func queue_len[T](q Queue[T]) i64`

How many items the queue holds.

```meem
import collections

func main():
    print(collections.queue_len(collections.queue_of([5, 6])))
```

```output
2
```

## `set_add`

`func set_add[T](s &Set[T], item take T)`

Adds `item` to the set (what is already there is not repeated).
usage: s = collections.set_of([1])  then  collections.set_add(&s, 2)  and its length becomes 2

## `set_has`

`func set_has[T](s Set[T], item T) bool`

Is `item` in the set?

```meem
import collections

func main():
    print(collections.set_has(collections.set_of([1, 2]), 2))
```

```output
true
```

## `set_remove`

`func set_remove[T](s &Set[T], item T) bool`

Removes `item` if it is there; returns whether it was.
usage: s = collections.set_of([1])  then  collections.set_remove(&s, 1)  gives true

## `set_len`

`func set_len[T](s Set[T]) i64`

How many items the set holds.

```meem
import collections

func main():
    print(collections.set_len(collections.set_of([1, 1])))
```

```output
1
```

## `Stack` (struct)

`items dynlist[T]`

Stack: last in, first out. Its items are a list, and its last item is the top of the stack.

## `Queue` (struct)

`items dynlist[T]`

Queue: first in, first out. It is taken from the front with pop_front.

## `Set` (struct)

`table dynmap[T, bool]`

Set: membership without repetition, over map[T, bool], so T's hash and equality are the map's.

## `Handle` (struct)

`number i64`, `age i64`

Handle: what knows one thing in a Slots[T] without owning it. It is small, so it is kept in a field, copied, compared
and used as a key. T says what it leads to: a handle of a shot is not taken for one of a unit. (since 0.25.0)

## `Mark` (struct)

`age i64`, `place i64`

Mark: for Slots alone. For each number: where its item is now, and the age of the handle that knows it.

## `Owner` (struct)

`number i64`, `age i64`

Owner: for Slots alone. For each item, the handle that knows it. Its age is 0 where an item was taken out.

## `Slots` (struct)

`items dynlist[T]`, `owners dynlist[Owner]`, `marks dynlist[Mark]`, `unused dynlist[i64]`, `gone i64`

Slots: things that come and go while others know them. The words of a dynlist work on it: h = append(units, x) gives the
handle of x, and then units[h], remove(units, h), contains(units, h), len(units), loop unit in units, and
loop h, unit in units  which goes from the oldest to the newest. The handle of a thing that was removed is dead for
ever: units[h] stops the program, and  unit = &units[h] ifnil:  asks first. A handle of another Slots is dead here
too; only a copy of this one knows it. What is inside is not open from outside. (since 0.25.0, with these words since 0.26.0)
