import gen

WHAT = "100,000 files, 200,000 commands, and the whole tree at the end"
STDIN = None


def prepare(folder, build):
    global STDIN
    STDIN = folder / "commands.txt"
    gen.main(100_000, 200_000, folder)
    return [folder / "files.txt"]
