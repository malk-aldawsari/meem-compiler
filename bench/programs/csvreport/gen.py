"""Sales in CSV, from a fixed seed:  gen.py <records> <file> [seed]"""
import random, sys


def main(count, path, seed=1):
    r = random.Random(seed)
    regions = ["Riyadh", '"Jeddah, west"', "Dammam", "Tabuk", '"Abha ""old town"""', "الرياض"]
    products = [f"item {i}" if i % 5 else f'"item {i}, large"' for i in range(3000)]
    with open(path, "w", newline="") as out:
        out.write("date,region,product,quantity,price,note\n")
        for i in range(count):
            if r.random() < 0.002:
                out.write(r.choice(["2026-01-01,short", '2026-01-01,Riyadh,"open quote,1,2.00,', "x,x,x,x,x,x",
                                    '2026-01-01,Riyadh,pen"cap,1,2.00,', ""]) + "\n")
                continue
            note = '"two\nlines"' if r.random() < 0.02 else ""
            out.write(f"2026-{r.randrange(1, 13):02}-{r.randrange(1, 29):02},{r.choice(regions)},{r.choice(products)},"
                      f"{r.randrange(1, 100)},{r.randrange(500)}.{r.randrange(100):02},{note}\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
