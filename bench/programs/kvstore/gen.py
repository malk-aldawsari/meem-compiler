"""Commands for kvstore, from a fixed seed:  gen.py <commands> <keys> <file> [seed]"""
import random, sys


def commands(count, keys, seed=1, reads=0.4):
    r = random.Random(seed)
    for _ in range(count):
        key = f"user:{r.randrange(keys)}"
        roll = r.random()
        if roll < reads:
            yield "get", key, ""
        elif roll < reads + 0.05:
            yield "delete", key, ""
        else:
            yield "set", key, f"name {r.randrange(10**9)} city {r.randrange(1000)}" + "\\" * (r.random() < 0.05)


def main(count, keys, path, seed=1):
    with open(path, "w") as out:
        for op, key, value in commands(count, keys, seed):
            out.write(f"{op} {key}" + (f" {value}" if op == "set" else "") + "\n")
        out.write("flush end\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], *map(int, sys.argv[4:]))
