"""A day at a bank, from a fixed seed:  gen.py <accounts> <orders> [seed]  (to the standard output)"""
import random, sys

UNITS = ["SAR", "USD", "EUR", "KWD"]


def orders(accounts, count, seed=1):
    r = random.Random(seed)
    for a in UNITS:
        for b in UNITS:
            if a != b: yield f"rate {a} {b} {r.randrange(200_000, 5_000_000) / 1e6:.6f}"
    for i in range(accounts):
        yield f"open client{i} {UNITS[i % 4]}"
        yield f"deposit client{i} {r.randrange(1, 10 ** 7) / 100:.2f}"
    batch = 0
    for _ in range(count):
        x, name = r.random(), lambda: f"client{r.randrange(accounts)}"
        if batch: batch -= 1
        if batch == 1: yield r.choice(["commit", "commit", "cancel"])
        elif x < 0.75: yield f"move {name()} {name()} {r.randrange(1, 10 ** 6) / 100:.2f}"
        elif x < 0.85: yield f"{r.choice(['deposit', 'withdraw'])} {name()} {r.randrange(1, 10 ** 5)}"
        elif x < 0.95 and not batch: yield r.choice(["undo", "undo", "redo"])
        elif not batch:
            batch = r.randrange(3, 9)
            yield "begin"
        else: yield f"show {name()}"
    if batch: yield "commit"
    yield "report"


if __name__ == "__main__":
    print("\n".join(orders(*map(int, sys.argv[1:]))))
