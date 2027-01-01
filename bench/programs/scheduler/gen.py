"""A large project with no circles, in a mixed order, from a fixed seed:  gen.py <tasks> <file> [seed]"""
import random, sys


def main(count, path, seed=1):
    r = random.Random(seed)
    names = [f"task-{i}" for i in range(count)]
    lines = []
    for i in range(count):
        needs = sorted({max(0, i - 1 - int(r.expovariate(1 / 200))) for _ in range(r.choice([0, 1, 2, 2, 3, 5]))} if i else set())
        lines.append(f"task {names[i]} {r.randrange(1, 100)}" + (" after " + ", ".join(names[n] for n in needs) if needs else ""))
    r.shuffle(lines)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
