"""A binary file with an uneven spread of bytes, from a fixed seed:  gen.py <bytes> <file> [seed]"""
import random, sys


def data(size, seed=1):
    r = random.Random(seed)
    alphabet = r.sample(range(256), 256)
    weights = [1 / (i + 1) ** 1.3 for i in range(256)]
    return bytes(r.choices(alphabet, weights, k=size))


if __name__ == "__main__":
    open(sys.argv[2], "wb").write(data(int(sys.argv[1]), *map(int, sys.argv[3:])))
