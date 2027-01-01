"""A folder of documents and a list of questions, from a fixed seed:  gen.py <documents> <words in each> <folder> [seed]"""
import random, sys
from pathlib import Path


def main(count, length, folder, seed=1):
    r = random.Random(seed)
    letters = "aeiourstlnmdkpbgh"
    vocabulary = list(dict.fromkeys("".join(r.choice(letters) for _ in range(r.randrange(2, 11))) for _ in range(40_000)))
    vocabulary[5:5] = ["السفينة", "ميناء", "بحر"]
    weights = [1 / (i + 3) for i in range(len(vocabulary))]
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        words = r.choices(vocabulary, weights, k=r.randrange(length // 4, length * 2))
        text = " ".join(
            w.capitalize() if r.random() < 0.1 else w + r.choice(["", "", "", ",", ".", "،", "\n"]) for w in words)
        sub = folder / f"part{i % 7}"
        sub.mkdir(exist_ok=True)
        (sub / f"doc{i:05}.txt").write_text(text)
    return [" ".join(r.choices(vocabulary, weights, k=r.randrange(1, 5))) for _ in range(count)]


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], *map(int, sys.argv[4:]))
