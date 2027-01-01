"""A list of files and commands on them, from a fixed seed:  gen.py <files> <commands> <folder> [seed]"""
import random, sys
from pathlib import Path


def files(count, seed=1, width=8, depth=6):
    r = random.Random(seed)
    made, folders = {}, [""]
    for i in range(count):
        if r.random() < 0.15 or len(folders) < width:
            base = r.choice(folders)
            if base.count("/") < depth:
                folders.append(f"{base}d{len(folders)}/")
        made[f"{r.choice(folders[1:])}f{i}"] = r.randrange(10_000)
    return made


def commands(made, count, seed=2, shows=False):
    """Most commands name what is there. One that an earlier command spoiled is refused, and that is meant."""
    r = random.Random(seed)
    paths = list(made)
    folders = sorted({p.rsplit("/", 1)[0] for p in paths})
    out = []
    for i in range(count):
        kind, any_path = r.random(), r.choice(paths if r.random() < 0.97 else folders)
        where = f"{r.choice(folders)}/n{i}"
        if kind < 0.2: out.append(f"file {where} {r.randrange(10_000)}"); paths.append(where)
        elif kind < 0.25: out.append(f"folder {where}"); folders.append(where)
        elif kind < 0.4: out.append(f"size {r.choice(paths)} {r.randrange(10_000)}")
        elif kind < 0.55: out.append(f"move {any_path} {where}"); (folders if any_path in folders else paths).append(where)
        elif kind < 0.6: out.append(f"copy {r.choice(paths if r.random() < 0.9 else folders[-20:])} {where}"); paths.append(where)
        elif kind < 0.68: out.append(f"remove {r.choice(paths if r.random() < 0.998 else folders)}")
        elif kind < 0.82: out.append("undo")
        elif kind < 0.9: out.append("redo")
        elif kind < 0.98 or not shows: out.append(f"total {any_path}")
        else: out.append(r.choice([f"show {any_path}", "show /", f"find {any_path.rsplit('/', 1)[-1]}"]))
    return out


def main(count, orders, folder, seed=1):
    made = files(count, seed)
    Path(folder, "files.txt").write_text("".join(f"{size} {path}\n" for path, size in made.items()))
    Path(folder, "commands.txt").write_text("\n".join(commands(made, orders, seed + 1)) + "\nshow /\n")


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], *map(int, sys.argv[4:]))
