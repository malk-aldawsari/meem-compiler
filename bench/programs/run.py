"""Builds the fifteen programs and their C versions, runs each pair on the same large input, and prints a table.

    python3 bench/programs/run.py                        all of them, five times each
    python3 bench/programs/run.py bank tree              these two
    python3 bench/programs/run.py --meem path/to/meem    another compiler (or MEEM=path); the default is 'meem' in the PATH
    python3 bench/programs/run.py --rounds 1 --json out.json

It needs gcc. The inputs are made from fixed seeds in build/ (about 400 MB at the most, one program at a time) and are removed after
each measurement. The two versions run in turn, and their outputs must be the same. The times are the middle of the rounds: measure on
a quiet machine, and trust the ratio more than the seconds.
"""
import argparse, hashlib, importlib.util, json, os, shutil, statistics, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"


def load(path):
    """plan.py with the gen.py beside it (each program has its own)."""
    sys.modules.pop("gen", None)
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(path.parent.name + "_" + path.stem, path)
        plan = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plan)
        return plan
    finally:
        sys.path.pop(0)


def build(program, meem):
    folder = BUILD / program
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run([*meem, "build", HERE / program / "main.me", "-o", folder / "meem"], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["gcc", "-O2", "-I", HERE, "-o", folder / "ref-c", HERE / program / "ref.c", "-lm"], check=True)
    return folder


def once(argv, stdin):
    """(seconds, peak memory in MB, exit code, digest of the output)"""
    stats = BUILD / "runstat.txt"
    with tempfile.TemporaryFile() as out:
        code = subprocess.run([BUILD / "runstat", stats, *map(str, argv)], stdout=out, stderr=subprocess.DEVNULL,
                              stdin=open(stdin) if stdin else subprocess.DEVNULL).returncode
        out.seek(0)
        digest = hashlib.sha256(out.read()).hexdigest()[:12]
    wall, _cpu, memory = map(float, stats.read_text().split())
    return wall, memory / 1024, code, digest


def measure(folder, plan, rounds):
    data = folder / "data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    try:
        args = plan.prepare(data, folder)
        runs = {"meem": [], "ref-c": []}
        for _ in range(rounds):
            for name in runs:
                if hasattr(plan, "reset"):
                    plan.reset(name)
                runs[name].append(once([folder / name, *args], getattr(plan, "STDIN", None)))
        middle = {name: (statistics.median(r[0] for r in rs), max(r[1] for r in rs)) for name, rs in runs.items()}
        # inside one round, so that what else the machine does weighs on both
        ratio = statistics.median(a[0] / b[0] for a, b in zip(runs["meem"], runs["ref-c"]))
        return {"meem": middle["meem"][0], "c": middle["ref-c"][0], "ratio": ratio, "meem_mb": middle["meem"][1], "c_mb": middle["ref-c"][1],
                "same_output": len({r[3] for rs in runs.values() for r in rs}) == 1, "what": plan.WHAT}
    finally:
        shutil.rmtree(data, ignore_errors=True)


def main():
    known = sorted(p.parent.name for p in HERE.glob("*/main.me"))
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("programs", nargs="*", metavar="program", help=", ".join(known))
    parser.add_argument("--meem", default=os.environ.get("MEEM", "meem"))
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--json", help="write the numbers to this file too")
    options = parser.parse_args()
    unknown = set(options.programs) - set(known)
    if unknown:
        parser.error(f"no program named {', '.join(sorted(unknown))}. there are: {', '.join(known)}")
    meem = options.meem.split(" ")
    if shutil.which(meem[0]) is None:
        parser.error(f"no compiler at '{meem[0]}': give its path with --meem")
    BUILD.mkdir(exist_ok=True)
    subprocess.run(["gcc", "-O2", "-o", BUILD / "runstat", HERE / "runstat.c"], check=True)
    rows, fine = {}, True
    print("| program | meem, s | C, s | times C | meem, MB | C, MB | what it does |\n|---|---|---|---|---|---|---|", flush=True)
    for program in options.programs or known:
        folder = build(program, meem)
        for plan in sorted((HERE / program).glob("plan*.py")):
            name = program + plan.stem.removeprefix("plan").replace("_", "-")
            row = rows[name] = measure(folder, load(plan), options.rounds)
            fine = fine and row["same_output"]
            mark = "" if row["same_output"] else "  **the outputs differ**"
            print(f"| {name} | {row['meem']:.2f} | {row['c']:.2f} | {row['ratio']:.1f} | {row['meem_mb']:.1f} | {row['c_mb']:.1f} | {row['what']}{mark} |", flush=True)
    if options.json:
        Path(options.json).write_text(json.dumps(rows, indent=1))
    sys.exit(0 if fine else 1)


if __name__ == "__main__":
    main()
