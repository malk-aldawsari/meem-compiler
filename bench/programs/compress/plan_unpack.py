import subprocess
import gen

WHAT = "unpack a file of 20 MB"
out = None


def prepare(folder, build):
    global out
    plain, packed = folder / "plain", folder / "packed"
    plain.write_bytes(gen.data(20_000_000))
    out = folder / "out"
    subprocess.run([build / "ref-c", "pack", plain, packed], check=True)
    return ["unpack", packed, out]


def reset(_):
    out.unlink(missing_ok=True)
