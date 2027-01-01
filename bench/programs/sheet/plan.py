import gen

WHAT = "50,200 cells in 10,000 rows, and 25,000 changes with a question after each"
STDIN = None


def prepare(folder, build):
    global STDIN
    STDIN = folder / "lines.txt"
    STDIN.write_text("\n".join(gen.lines(10_000, 25_000)) + "\n")
    return []
