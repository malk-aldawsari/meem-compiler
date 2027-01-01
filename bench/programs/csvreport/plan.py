import gen

WHAT = "1,000,000 CSV records, by product"


def prepare(folder, build):
    gen.main(1_000_000, folder / "sales.csv")
    return ["--by", "product", folder / "sales.csv"]
