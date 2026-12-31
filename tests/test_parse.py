# my_compiler/tests/test_parse.py
"""parse صارمة (0.23.0): آلاف النصوص العشوائية القريبة من الأعداد، والمقبول منها ما يصفه نمط مكتوب هنا وحده، في run وفي الملف المبني."""
import os
import random
import re
import subprocess
import tempfile
import unittest

from .test_lifetime import COMMAND, PROJECT_ROOT

WHOLE = re.compile(r"-?[0-9]+\Z")
FRACTION = re.compile(r"-?[0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)?\Z")
NAMED = {"inf": "inf", "-inf": "-inf", "nan": "nan"}
RANGES = {"i64": (-2**63, 2**63 - 1), "i32": (-2**31, 2**31 - 1), "i8": (-128, 127), "u8": (0, 255), "u16": (0, 65535)}
PROGRAM = """func main():
    loop:
        line = read_line()
        if line == nil:
            stop
""" + "".join(f"""        {t}_n = parse(line, {t}) iferr:
            print("{t}", error_name(err))
            skip_{t} = true
            {t}_n = 0
        if not skip_{t}:
            print("{t}", {t}_n)
""".replace(f"skip_{t} = true", f"ok_{t} = false").replace(f"not skip_{t}", f"ok_{t}").replace(f"        {t}_n = parse", f"        ok_{t} = true\n        {t}_n = parse", 1)
                    for t in (*RANGES, "f64"))
FIXED = ["", " ", "-", "+", "+5", " 5", "5 ", "\t5", "5.", ".5", "-.5", "1e", "1e+", "e5", "--5", "0x1F", "1_000", "٥", "1٥", "٢.٥", "infinity", "+inf", "Inf", "INF", "NaN", "-nan",
         "9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809", "255", "256", "-1", "-0", "00012", "1.5", "1e5", "1E-5", "1e+5",
         "1e400", "-1e400", "1e-400", "99999999999999999999999", "2.5.1", "1e5.0", "5 ", "﻿5", "5,0", "5٫0"]


def expected(text):
    out = []
    for t, (low, high) in RANGES.items():
        ok = WHOLE.match(text)
        out.append(f"{t} " + ("InvalidFormat" if not ok else str(int(text)) if low <= int(text) <= high else "OutOfRange"))
    if text in NAMED:
        out.append(f"f64 {text}")
    elif not FRACTION.match(text):
        out.append("f64 InvalidFormat")
    else:
        out.append(("f64", float(text)) if abs(float(text)) != float("inf") else "f64 OutOfRange")
    return out


class ParseTests(unittest.TestCase):
    def test_what_is_accepted_is_what_the_rule_says(self):
        r = random.Random(23)
        texts = FIXED + ["".join(r.choice("0123456789" * 3 + "+-.eE ٣inf_x") for _ in range(r.randint(1, 7))) for _ in range(3000)]
        want = [line for text in texts for line in expected(text)]
        with tempfile.TemporaryDirectory(prefix="meem-parse-") as tmp:
            path, exe = os.path.join(tmp, "p.me"), os.path.join(tmp, "p")
            with open(path, "w", encoding="utf-8") as f:
                f.write(PROGRAM)
            env = dict(os.environ, PYTHONPATH=PROJECT_ROOT, PYTHONDONTWRITEBYTECODE="1")
            built = subprocess.run([*COMMAND, "build", path, "-o", exe], capture_output=True, env=env, cwd=tmp)
            self.assertEqual(built.returncode, 0, built.stderr.decode())
            for command in ([*COMMAND, "run", path, "--debug-mem"], [exe]):
                p = subprocess.run(command, input="".join(t + "\n" for t in texts).encode(), capture_output=True, env=env, cwd=tmp, timeout=120)
                self.assertEqual((p.returncode, p.stderr.decode()), (0, ""))
                got = p.stdout.decode().splitlines()
                self.assertEqual(len(got), len(want))
                for i, (a, b) in enumerate(zip(got, want)):
                    if isinstance(b, tuple):
                        same = a.startswith("f64 ") and a[4:] != "InvalidFormat" and float(a[4:]) == b[1]
                    else:
                        same = a == b
                    self.assertTrue(same, f"{texts[i // (len(RANGES) + 1)]!r}: {a!r}, not {b!r}")


if __name__ == "__main__":
    unittest.main()
