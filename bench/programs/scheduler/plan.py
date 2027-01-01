import gen

WHAT = "200,000 tasks with about 430,000 links, shared out among 50 workers"


def prepare(folder, build):
    gen.main(200_000, folder / "tasks.txt")
    return ["--workers", "50", folder / "tasks.txt"]
