import gen

WHAT = "1,000,000 log lines"


def prepare(folder, build):
    gen.main(1_000_000, folder / "access.log")
    return [folder / "access.log"]
