import shutil, zlib
import gen

WHAT = "opens a log of 200,000 records, then 500,000 commands (55% set, 40% get, 5% delete)"
STDIN = None
folder = None


def line(body):
    return f"{zlib.crc32(body.encode())} {body}\n"


def prepare(where, build):
    global STDIN, folder
    folder, STDIN = where, where / "commands.txt"
    gen.main(500_000, 400_000, STDIN)
    with open(where / "base.log", "w") as f:
        f.write(line("B 0"))
        f.writelines(line(f"S user:{i * 2}\tfirst value {i}") for i in range(200_000))
    return [where / "db", "run"]


def reset(_):
    shutil.rmtree(folder / "db", ignore_errors=True)
    (folder / "db").mkdir()
    shutil.copy(folder / "base.log", folder / "db" / "00000001.log")
