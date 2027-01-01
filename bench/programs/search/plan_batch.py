import subprocess
import gen

WHAT = "load the index of 3,000 documents and answer 3,000 queries"
STDIN = None


def prepare(folder, build):
    global STDIN
    queries = gen.main(3000, 400, folder / "docs")
    STDIN = folder / "queries.txt"
    STDIN.write_text("\n".join(queries) + "\n")
    meem = build / "meem"
    subprocess.run([meem, "index", folder / "docs", folder / "index.txt"], check=True)
    return ["batch", folder / "index.txt"]
