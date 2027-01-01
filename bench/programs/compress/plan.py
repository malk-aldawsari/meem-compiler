import gen

WHAT = "pack a file of 20 MB"
out = None


def prepare(folder, build):
    global out
    plain, packed = folder / "plain", folder / "packed"
    plain.write_bytes(gen.data(20_000_000))
    out = folder / "out"
    return ["pack", plain, out]


def reset(_):
    out.unlink(missing_ok=True)
