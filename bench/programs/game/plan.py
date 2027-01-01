import gen

WHAT = "2,200 units at the start on 600 x 600 cells, 1,500 times"


def prepare(folder, build):
    (folder / "arena.txt").write_text(gen.arena(2200, 600, 600))
    return ["--end", folder / "arena.txt", "1500"]
