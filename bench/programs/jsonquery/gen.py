"""A large JSON file, from a fixed seed:  gen.py <records> <file> [seed]"""
import json, random, sys

WORDS = "قلم دفتر كتاب pen paper ink café naïve \"quoted\" back\\slash tab\there new\nline 😀 x".split(" ")


def record(r, i):
    return {"id": i, "name": " ".join(r.choices(WORDS, k=r.randrange(1, 4))), "price": r.choice([r.randrange(1000), round(r.random() * 100, 2), r.random() * 1e-5]),
            "active": r.random() < 0.7, "owner": r.choice([None, {"city": r.choice(["Riyadh", "Jeddah", "مكة"]), "age": r.randrange(18, 90)}]),
            "tags": r.choices(["new", "old", "sale", "خصم"], k=r.randrange(4))}


def main(count, path, seed=1, ascii_only=False):
    r = random.Random(seed)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"made": "gen.py", "records": [record(r, i) for i in range(count)]}, f, ensure_ascii=ascii_only, indent=1)


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
