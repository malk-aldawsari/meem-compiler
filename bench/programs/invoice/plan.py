import gen

WHAT = "200,000 invoices (about a million items), --summary"


def prepare(folder, build):
    gen.main(200_000, folder / "invoices.txt")
    return ["--summary", folder / "invoices.txt"]
