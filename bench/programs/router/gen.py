"""A map that is a grid, and questions about it, from a fixed seed:  gen.py <width> <height> <file> [seed]"""
import random, sys


def roads(width, height, seed=1):
    r = random.Random(seed)
    out = []
    for y in range(height):
        for x in range(width):
            for nx, ny in ((x + 1, y), (x, y + 1)):
                if nx < width and ny < height and r.random() < 0.93:
                    out.append(f"road p{x}-{y} p{nx}-{ny} {r.randrange(50, 2000)} {r.choice([30, 40, 60, 80, 120])}" + (" oneway" if r.random() < 0.1 else ""))
    for _ in range(width * height // 100):          # long fast roads
        a, b, c, d = r.randrange(width), r.randrange(height), r.randrange(width), r.randrange(height)
        out.append(f"road p{a}-{b} p{c}-{d} {(abs(a - c) + abs(b - d)) * r.randrange(700, 1500)} 120")
    r.shuffle(out)
    return out


def questions(width, height, count, seed=2):
    r = random.Random(seed)
    return "".join(f"p{r.randrange(width)}-{r.randrange(height)} p{r.randrange(width)}-{r.randrange(height)}\n" for _ in range(count))


def main(width, height, path, seed=1):
    with open(path, "w") as f:
        f.write("\n".join(roads(width, height, seed)) + "\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], *map(int, sys.argv[4:]))
