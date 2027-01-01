"""Invoices, from a fixed seed:  gen.py <invoices> <file> [seed]"""
import random, sys


def main(count, path, seed=1):
    r = random.Random(seed)
    with open(path, "w") as out:
        for i in range(count):
            out.write(f"invoice: INV-{i + 1}\ndate: 2026-{r.randrange(1, 13):02}-{r.randrange(1, 29):02}\ncustomer: Customer {r.randrange(5000)}\n")
            if r.random() < 0.4:
                out.write(f"discount: {r.choice(['5%', '10%', '2.5%', '33.33%', '0.01%', '100%'])}\n")
            for _ in range(r.randrange(1, 10)):
                quantity = r.choice([str(r.randrange(1, 50)), f"{r.randrange(9)}.{r.randrange(1, 1000):03}"])
                price = f"{r.randrange(2000)}.{r.randrange(100):02}" if r.random() < 0.998 else "12.345"
                out.write(f"item: Product {r.randrange(900)} | {quantity} | {price} | {r.choice(['15%', '15%', '5%', '0%', '7.5%'])}\n")
            out.write("\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
