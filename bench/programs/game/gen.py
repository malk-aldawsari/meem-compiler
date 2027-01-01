"""An arena, from a fixed seed:  gen.py <units> <width> <height> <file> [seed]"""
import random, sys


def arena(count, width, height, seed=1, players=0.45):
    r = random.Random(seed)
    lines = [f"arena {width} {height}"]
    for i in range(count):
        kind = "player" if r.random() < players else r.choice(["hunter", "hunter", "archer", "nest"])
        health = {"player": r.randrange(10, 60), "hunter": 6, "archer": 5, "nest": r.randrange(10, 40)}[kind]
        lines.append(f"{kind} {kind[0]}{i} {r.randrange(width)} {r.randrange(height)} {health}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    open(sys.argv[4], "w").write(arena(*map(int, sys.argv[1:4]), *map(int, sys.argv[5:])))
