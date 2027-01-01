import gen

WHAT = "100,000 accounts and 400,000 orders"
STDIN = None


def prepare(folder, build):
    global STDIN
    STDIN = folder / "orders.txt"
    STDIN.write_text("\n".join(gen.orders(100_000, 400_000)) + "\n")
    return []
