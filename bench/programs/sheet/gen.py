"""A large session of a sheet, from a fixed seed:  gen.py <rows> <changes> [seed]  (to the standard output)"""
import random, sys


def lines(rows, changes, seed=1):
    """Each row is a line of an invoice: a quantity, a price, a discount, and a running total that starts again every 50 rows. The totals are at the bottom."""
    r = random.Random(seed)
    for i in range(1, rows + 1):
        yield f"A{i} = {r.randrange(1, 100)}"
        yield f"B{i} = {r.randrange(1, 10000) / 100}"
        yield f"C{i} = A{i} * B{i}"
        yield f"D{i} = IF(C{i} > 1000, C{i} * 0.9, C{i})"
        yield f"E{i} = D{i}" if i % 50 == 1 else f"E{i} = E{i - 1} + D{i}"
        if i % 50 == 0: yield f"F{i // 50} = AVG(D{i - 49}:D{i}) + MAX(C{i - 49}:C{i}) - MIN(A{i - 49}:B{i})"
    for _ in range(changes):
        i = r.randrange(1, rows + 1)
        yield f"{r.choice('AB')}{i} = {r.randrange(1, 100)}"
        yield f"? {r.choice([f'E{i}', f'F{(i + 49) // 50}', f'D{i}'])}"
    yield "?"


if __name__ == "__main__":
    print("\n".join(lines(*map(int, sys.argv[1:]))))
