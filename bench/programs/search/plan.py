import gen

WHAT = "index 3,000 documents of about 1.3 million words"


def prepare(folder, build):
    gen.main(3000, 400, folder / "docs")
    return ["index", folder / "docs", folder / "index.txt"]
