"""The log of a server, from a fixed seed:  gen.py <lines> <file> [seed]"""
import random, sys


def main(count, path, seed=1):
    r = random.Random(seed)
    pages = [f"/{a}/{b}" for a in ("shop", "blog", "api", "img", "user") for b in range(400)]
    clients = [f"10.{r.randrange(256)}.{r.randrange(256)}.{r.randrange(1, 255)}" for _ in range(50_000)]
    statuses = [200] * 80 + [304] * 8 + [302] * 3 + [404] * 5 + [500] * 2 + [503, 400]
    with open(path, "w") as out:
        for i in range(count):
            if r.random() < 0.002:
                out.write(r.choice(["truncated li", "", '1.2.3.4 - - [x] "GET', "??? !!!"]) + "\n")
                continue
            client = clients[int(r.paretovariate(0.6)) % len(clients)]
            query = f"?q={r.randrange(1000)}" if r.random() < 0.3 else ""
            millis = int(r.expovariate(1 / 60)) + (r.randrange(30_000) if r.random() < 0.001 else 0)
            stamp = f"[01/Mar/2026:{i // 3600 % 24:02}:{i // 60 % 60:02}:{i % 60:02} +0300]"
            out.write(f'{client} - - {stamp} "GET {r.choice(pages)}{query} HTTP/1.1" {r.choice(statuses)} '
                      f"{r.randrange(200, 90_000)} {millis // 1000}.{millis % 1000:03}\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2], *map(int, sys.argv[3:]))
