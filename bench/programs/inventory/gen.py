"""Orders for a store room, from a fixed seed:  gen.py <orders> <file> [seed]"""
import random, sys


def commands(count, seed=1, items=2000, places=8):
    r = random.Random(seed)
    where = [f"store-{i}" for i in range(places)]
    orders = 0

    def goods(n):
        return " ".join(f"item-{r.randrange(items)} {r.randrange(1, 40)}" for _ in range(r.randrange(1, n)))

    def one():
        nonlocal orders
        roll = r.random()
        if roll < 0.4: return f"receive {r.choice(where)} {goods(6)}"
        if roll < 0.6: return f"transfer {r.choice(where)} {r.choice(where)} {goods(3)}"
        if roll < 0.85:
            orders += 1
            return f"order O-{orders} {r.choice(where)} {goods(4)}"
        return f"{r.choice(['ship', 'cancel'])} O-{r.randrange(max(1, orders - 200), orders + 2)}"
    while count > 0:
        if r.random() < 0.1:
            n = r.randrange(1, 5)
            yield "begin"
            for _ in range(n): yield one()
            yield "commit"
            count -= n
        else:
            yield one()
            count -= 1


def main(count, path, seed=1):
    with open(path, "w") as f:
        f.writelines(c + "\n" for c in commands(count, seed))


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
