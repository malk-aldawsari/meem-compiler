import gen

WHAT = "a map of 160,000 places and 300,000 roads, and 10 questions"
STDIN = None


def prepare(folder, build):
    global STDIN
    STDIN = folder / "questions.txt"
    gen.main(400, 400, folder / "map.txt")
    STDIN.write_text(gen.questions(400, 400, 10))
    return [folder / "map.txt"]
