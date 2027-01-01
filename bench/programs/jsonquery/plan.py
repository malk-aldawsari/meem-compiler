import gen

WHAT = "the titles of some of 150,000 records, from a file of 38 MB"


def prepare(folder, build):
    gen.main(150_000, folder / "data.json")
    return [folder / "data.json", '.records[?.owner.age > 60].name']
