import gen

WHAT = "10 rules on 60,000 records"


def prepare(folder, build):
    gen.main(60_000, folder / "shop.rules", folder / "orders.txt")
    return ["run", folder / "shop.rules", folder / "orders.txt"]
