import gen

WHAT = "200,000 commands, each transaction flushed to the journal before it is confirmed"
STDIN = None
journal = None


def prepare(folder, build):
    global STDIN, journal
    STDIN, journal = folder / "commands.txt", folder / "journal.txt"
    gen.main(200_000, STDIN)
    return ["run", journal]


def reset(_):
    journal.unlink(missing_ok=True)
