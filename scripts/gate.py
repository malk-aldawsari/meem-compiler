#!/usr/bin/env python3
# my_compiler/scripts/gate.py
"""
بوابة الدمج والإصدار. كل ما فيها يُشغَّل على إيداع واحد وحزمة واحدة، وخلاصتها في GATE.txt، ورمز خروجها 0 إن نجح كل شيء.

    scripts/gate.sh مجلد_السجلات [مجلد_الحزمة] [--fresh] [--only خطوة,خطوة]

**المراحل.** (أ) فحص سريع: بناء الحزمة، وفحوص القبول، والجزء الأول من كل نوع من البذور، والأمثلة؛ ثم بقية القبول: البرامج المرجعية أربع مرات. إن فشل شيء منه توقفت. (ب) قياس الأداء وحده
والجهاز هادئ. (ج) الطويل: المجموعة الكاملة، والثقيلة، وValgrind، وبقية البذور على الجهاز وداخل حاويتين.

**التوازي.** كل خطوة أجزاء مستقلة، كلٌّ في عملية. عددها معاً: 75% من الأنوية، ولا يبدأ جزء إلا إن بقي بعده 1 غ.ب متاحاً (سياسة CLAUDE.md). وإن نزل
المتاح تحت 700 م.ب أُوقف آخر ما بدأ وأُعيد لاحقاً.

**التغطية.** كل جزء يسجّل ما شغّله فعلاً باسمه (tests/shard.py)، والخطوة تفشل إن لم يساوِ اتحادُ أجزائها القائمةَ كلها. وكل ملف tests/test_*.py له خطوة، وإلا فشلت.

**الاستئناف.** نتيجة كل جزء ناجح تُحفظ في build/gate-cache بتجزئة ما يعتمد عليه: محتوى الحزمة (بلا هوية الإيداع والتاريخ)، والاختبار وما يستورده،
والسكربت، وهذا الملف، وإصدارات الأدوات. فالإعادة تشغّل ما تغيّر أو فشل وحده، وGATE.txt تقول ما أُخذ ومن أي إيداع. ‎--fresh‎ لا تقرأ شيئاً محفوظاً.

‎--only‎ للتجربة: يشغّل خطوات بعينها، ورمز الخروج 3 إن نجحت: ليست بوابة كاملة.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ROOT = os.path.dirname(REPO)
PY = os.environ.get("GATE_PYTHON") or os.path.join(ROOT, ".env", "bin", "python")
ENGINE = os.environ.get("ENGINE", "podman")
CACHE = os.path.join(REPO, "build", "gate-cache")
IMAGES = {"debian": "docker.io/library/debian:12-slim", "ubuntu": "docker.io/library/ubuntu:22.04"}
SEEDS = os.environ.get("FUZZ_SEEDS", "0-499")
LIFE_SEEDS = os.environ.get("LIFE_SEEDS", "0-499")
SHAPE_SEEDS = os.environ.get("SHAPE_SEEDS", "0-499")
LIFE_SPOILS = os.environ.get("LIFE_SPOILS", "4")
RESERVE_MB, DANGER_MB = 1024, 700
DIFFERENTIAL_TESTS = 4


def size(spec):
    low, _, high = spec.partition("-")
    return int(high or low) - int(low) + 1


# أجزاء البذور: عشرون بذرة في كل جزء، والأول منها في الفحص السريع
PARTS = max(1, size(SEEDS) // 20)
LIFE_PARTS = max(1, size(LIFE_SEEDS) // 20)
SHAPE_PARTS = max(1, size(SHAPE_SEEDS) // 20)


def memory():
    """(الكلية، المتاحة) بالميغابايت."""
    info = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            name, value = line.split(":")
            info[name] = int(value.split()[0]) // 1024
    return info["MemTotal"], info["MemAvailable"]


def command_output(*command):
    try:
        done = subprocess.run(command, capture_output=True, text=True, cwd=REPO, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.strip()


def digest(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(repr(p).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def clock(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


# ------------------------------------------------------------------ ما تعتمد عليه الخطوات

class Inputs:
    """تجزئات ملفات الإيداع (الشجرة نظيفة، فهي ما على القرص)، والأدوات، والحزمة."""

    def __init__(self):
        self.files = {}
        for line in command_output("git", "-c", "core.quotepath=off", "ls-files", "-s").split("\n"):
            meta, _, path = line.partition("\t")
            self.files[path] = meta
        self.gate = digest(self.files.get("scripts/gate.py"), self.files.get("tests/shard.py"))
        self.python = command_output(PY, "-c", "import platform, sys, llvmlite; print(sys.version, llvmlite.__version__, platform.libc_ver())")
        self.valgrind = command_output("valgrind", "--version")
        self.toolchain = digest(*sorted((os.path.relpath(p, REPO), os.path.getsize(p)) for p in
                                        glob.glob(os.path.join(REPO, "build", "toolchain", "**"), recursive=True) if os.path.isfile(p)))
        self.compiler = self.pick(lambda p: re.match(r"[^/]+\.py$|stdlib/", p))

    def pick(self, wanted):
        return digest(*[(p, m) for p, m in sorted(self.files.items()) if wanted(p)])

    def named(self, *names):
        missing = [n for n in names if n not in self.files]
        if missing:
            raise SystemExit(f"gate.py: ملف لا وجود له في الإيداع: {missing}")
        return digest(*[(n, self.files[n]) for n in names])


# سكربتات لا يقرؤها اختبار من المجموعة: تغييرها لا يعيد المجموعة
NOT_IN_SUITE = re.compile(r"scripts/(gate\.(sh|py)|test-bundle\.py|valgrind-check\.sh|bench-verdict\.py|package-release\.sh|build-bundle.*\.sh|container-limits\.sh"
                          r"|asan-check\.sh|fetch-toolchain\.sh|bundle_entry\.py|write_notice\.py|glibc_floor\.py)$|CLAUDE\.md$")
IDENTITY = ("build", "commit", "dirty", "built")


def bundle_content(folder):
    """تجزئة محتوى الحزمة بلا هوية الإيداع والتاريخ: حزمتان من شيفرة واحدة لهما التجزئة نفسها."""
    h = hashlib.sha256()
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(root, name)
            h.update(os.path.relpath(path, folder).encode("utf-8") + b"\0")
            if os.path.islink(path):
                h.update(os.readlink(path).encode("utf-8"))
                continue
            h.update(oct(os.stat(path).st_mode & 0o111).encode())
            if name in ("bundle-info.json", "build_info.json"):
                with open(path, encoding="utf-8") as f:
                    info = json.load(f)
                h.update(json.dumps({k: v for k, v in info.items() if k not in IDENTITY}, sort_keys=True).encode())
            elif name == "base_library.zip":        # أزمنة ملفاته وحدها تختلف بين بناء وآخر
                with zipfile.ZipFile(path) as z:
                    h.update(json.dumps(sorted((i.filename, i.CRC, i.file_size) for i in z.infolist())).encode())
            else:
                with open(path, "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ الأجزاء وتشغيلها

class Unit:
    """عملية واحدة من خطوة. key: تجزئة ما تعتمد عليه، أو None لما لا يُحفظ."""

    def __init__(self, name, command, env=None, needs=600, depends=(), cwd=ROOT, timeout=5400, judge=None):
        self.name, self.command, self.env, self.needs = name, command, env or {}, needs
        self.depends, self.cwd, self.timeout, self.judge = depends, cwd, timeout, judge
        self.result, self.reused, self.seconds, self.real = None, None, 0.0, {}


class Gate:
    def __init__(self, options):
        self.options = options
        self.logs = os.path.abspath(options.logs)
        os.makedirs(self.logs, exist_ok=True)
        os.makedirs(CACHE, exist_ok=True)
        self.summary = open(os.path.join(self.logs, "GATE.txt"), "w", encoding="utf-8")
        self.tmp = tempfile.mkdtemp(prefix="meem-gate-")
        self.running, self.containers = [], []
        self.rows, self.failed = [], []
        self.jobs = max(1, (os.cpu_count() or 1) * 3 // 4)
        if os.environ.get("GATE_JOBS"):
            self.jobs = min(self.jobs, max(1, int(os.environ["GATE_JOBS"])))
        self.commit = command_output("git", "rev-parse", "HEAD")
        self.bundle = self.content = None
        self.started = time.time()

    def note(self, text):
        print(text, flush=True)
        self.summary.write(text + "\n")
        self.summary.flush()

    # ------------------------------------------------------------- المحفوظ

    def cache_file(self, step, unit):
        if unit.depends is None:
            return None
        command = [str(a).replace(self.bundle or "\0", "<bundle>") for a in unit.command]
        env = sorted((k, v.replace(self.bundle or "\0", "<bundle>")) for k, v in unit.env.items() if k not in ("TMPDIR",))
        command = [a.replace(self.logs, "<logs>").replace(self.tmp, "<tmp>") for a in command]
        return os.path.join(CACHE, digest(step, unit.name, command, env, self.inputs.gate, self.inputs.python, *unit.depends)[:40] + ".json")

    def recall(self, step, unit):
        path = self.cache_file(step, unit)
        if path is None or self.options.fresh or not os.path.exists(path):
            return False
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return False
        unit.result, unit.seconds, unit.reused = saved["result"], saved["seconds"], saved["commit"]
        return True

    def remember(self, step, unit):
        path = self.cache_file(step, unit)
        if path is None:
            return
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"step": step, "unit": unit.name, "commit": self.commit[:7], "when": time.strftime("%Y-%m-%d %H:%M"),
                       "seconds": unit.seconds, "result": unit.result}, f, ensure_ascii=False)
        os.replace(path + ".tmp", path)

    # ------------------------------------------------------------- التشغيل

    def start(self, step, unit):
        folder = os.path.join(self.logs, step)
        os.makedirs(folder, exist_ok=True)
        unit.log = os.path.join(folder, unit.name.replace("/", "-") + ".log")
        unit.out = os.path.join(folder, unit.name.replace("/", "-") + ".json")
        if os.path.exists(unit.out):
            os.remove(unit.out)
        work = tempfile.mkdtemp(prefix="u-", dir=self.tmp)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", TMPDIR=work)
        for name in [n for n in env if n.startswith(("MEEM_", "FUZZ_", "LIFE_", "SHAPE_", "UPDATE_GOLDEN"))]:
            del env[name]                       # لا يغيّر الاختبارَ متغيرٌ في قشرة من شغّل البوابة
        env.update(unit.env)
        env.update(unit.real)                   # اسم الحاوية: ليس مما تعتمد عليه النتيجة
        command = [str(a).replace("<out>", unit.out) for a in unit.command]
        unit.began = time.time()
        unit.stream = open(unit.log, "w", encoding="utf-8")
        unit.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=unit.stream, stderr=subprocess.STDOUT, env=env, cwd=unit.cwd,
                                        start_new_session=True)
        self.running.append(unit)

    def kill(self, unit):
        try:
            os.killpg(unit.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        unit.process.wait()
        unit.stream.close()
        if unit in self.running:
            self.running.remove(unit)

    def finish(self, unit):
        unit.stream.close()
        self.running.remove(unit)
        unit.seconds = time.time() - unit.began
        code = unit.process.returncode
        if unit.judge is not None:
            unit.result = unit.judge(unit, code)
        elif "<out>" in unit.command:
            try:
                with open(unit.out, encoding="utf-8") as f:
                    unit.result = json.load(f)
            except (OSError, ValueError):
                unit.result = {"ok": False, "failed": [f"{unit.name}: انتهت بلا نتيجة (رمز {code})"], "ran": [], "items": {}}
            unit.result["ok"] = unit.result["ok"] and code == 0
        else:
            unit.result = {"ok": code == 0}

    def run_units(self, step, units):
        """يشغّل الأجزاء معاً ضمن حد الموارد. الأطول أولاً كما رُتّبت."""
        waiting = [u for u in units if u.result is None and not self.recall(step, u)]
        low_since = None
        while waiting or self.running:
            for unit in list(self.running):
                if unit.process.poll() is not None:
                    self.finish(unit)
                    if unit.result["ok"]:
                        self.remember(step, unit)
                    else:
                        print(f"    فشل: {step}/{unit.name}: {unit.log}", flush=True)
                elif time.time() - unit.began > unit.timeout:
                    self.kill(unit)
                    unit.seconds = time.time() - unit.began
                    unit.result = {"ok": False, "failed": [f"{unit.name}: تجاوز {unit.timeout} ث"], "ran": [], "items": {}}
            _total, available = memory()
            if available < DANGER_MB and len(self.running) > 1:
                last = max(self.running, key=lambda u: u.began)
                self.kill(last)
                waiting.insert(0, last)
                self.note(f"  المتاح {available} م.ب: أُوقف {last.name} ويُعاد لاحقاً")
            while waiting and len(self.running) < self.jobs:
                available = memory()[1] - sum(max(0, u.needs - 200) for u in self.running if time.time() - u.began < 20)
                fits = next((u for u in waiting if available - u.needs >= RESERVE_MB), None)
                if fits is None and self.running:
                    break                       # ينتهي أحدها فيعود متسع
                if fits is None:
                    low_since = low_since or time.time()
                    waited = time.time() - low_since
                    if waited > 300 and available >= RESERVE_MB + 300:
                        fits = min(waiting, key=lambda u: u.needs)       # وحده، ولا يزاحمه شيء
                    else:
                        if waited > 1200:
                            for u in waiting:
                                u.result = {"ok": False, "failed": [f"{u.name}: المتاح تحت الحد عشرين دقيقة"], "ran": [], "items": {}}
                            waiting = []
                        break
                low_since = None
                waiting.remove(fits)
                self.start(step, fits)
            time.sleep(0.5 if self.running else 30 if waiting else 0)

    def step(self, name, title, units, expected=None, count=None, began=None):
        """خطوة: تُشغَّل، وتُجمع، وتُفحص تغطيتها. expected: كل ما يجب أن يُشغَّل. ترجع نجاحها."""
        self.note(f"== {title}")
        began = began or time.time()
        self.run_units(name, units)
        wall = time.time() - began
        problems = [f for u in units if not u.result["ok"] for f in (u.result.get("failed") or [u.name])]
        ran = [t for u in units for t in u.result.get("ran", ())]
        if expected is not None:
            missing = sorted(set(expected) - set(ran))
            extra = sorted(set(ran) - set(expected))
            if missing or extra:
                problems.append(f"التغطية ناقصة: {len(missing)} لم تُشغَّل، منها {missing[:2]}" if missing else f"اختبارات خارج القائمة: {extra[:2]}")
        items = {}
        for u in units:
            for group, seen in u.result.get("items", {}).items():
                entry = items.setdefault(group, {"all": set(), "mine": []})
                entry["all"].update(seen["all"])
                entry["mine"] += seen["mine"]
        for group, entry in items.items():
            left = entry["all"] - set(entry["mine"])
            if left and self.whole(name, units):
                problems.append(f"{group}: {len(left)} لم تُشغَّل، منها {sorted(left)[:2]}")
        self.items.setdefault(name, {})
        for group, entry in items.items():
            kept = self.items[name].setdefault(group, {"all": set(), "mine": set()})
            kept["all"] |= entry["all"]
            kept["mine"].update(entry["mine"])
        reused = [u for u in units if u.reused]
        text = count(units, ran, items) if count else ""
        note = f"  {'نجحت' if not problems else 'فشلت'}  {text}  الزمن {clock(wall)}"
        if reused:
            note += f"  (أُخذ {len(reused)} من {len(units)} جزءاً محفوظاً: {', '.join(sorted({u.reused for u in reused}))}؛ لم يتغير ما تعتمد عليه)"
        self.note(note)
        for p in problems[:12]:
            self.note(f"    {p}")
        self.rows.append((title, wall, sum(u.seconds for u in units), not problems, len(reused), len(units)))
        if problems:
            self.failed.append(title)
        return not problems

    def whole(self, name, units):
        """هل في هذه الخطوة كل أجزاء البذور؟ (الجزء الأول منها في الفحص السريع، والبقية في خطوتها)"""
        return name not in ("quick", "life", "shapes", "seeds-host")

    # ------------------------------------------------------------- الخطوات

    def shard(self, *targets, part=None, items=None, out=True):
        command = [PY, "-m", "my_compiler.tests.shard", "--out", "<out>"]
        if part:
            command += ["--part", part]
        return command + list(targets)

    def seed_unit(self, index, compiler, depends):
        return Unit(f"part-{index:02d}", [PY, "-m", "my_compiler.tests.shard", "--out", "<out>", "test_differential"],
                    {"FUZZ_SEEDS": SEEDS, "MEEM_PART": f"{index}/{PARTS}", "MEEM_COMMAND": json.dumps(compiler)}, depends=depends)

    def life_unit(self, index):
        return Unit(f"part-{index:02d}", [PY, "-m", "my_compiler.tests.shard", "--out", "<out>", "test_lifetime"],
                    {"LIFE_SEEDS": LIFE_SEEDS, "LIFE_SPOILS": LIFE_SPOILS, "LIFE_VALGRIND": "1", "LIFE_WORKERS": "1",
                     "MEEM_PART": f"{index}/{LIFE_PARTS}", "MEEM_COMMAND": json.dumps([os.path.join(self.bundle, "meem")])},
                    depends=("life", self.content, self.inputs.compiler, self.inputs.valgrind,
                             self.inputs.named("tests/test_lifetime.py", "tests/fuzz_life.py", "tests/__init__.py")))

    def shape_unit(self, index):
        return Unit(f"part-{index:02d}", [PY, "-m", "my_compiler.tests.shard", "--out", "<out>", "test_shapes"],
                    {"SHAPE_SEEDS": SHAPE_SEEDS, "LIFE_VALGRIND": "1", "LIFE_WORKERS": "1", "MEEM_PART": f"{index}/{SHAPE_PARTS}",
                     "MEEM_COMMAND": json.dumps([os.path.join(self.bundle, "meem")])},
                    depends=("shapes", self.content, self.inputs.compiler, self.inputs.valgrind,
                             self.inputs.named("tests/test_shapes.py", "tests/fuzz_shapes.py", "tests/test_lifetime.py", "tests/fuzz_life.py", "tests/__init__.py")))

    def seed_depends(self, where):
        migrate = [p for p in self.inputs.files if re.match(r"scripts/migrate_0_\d+\.py$", p)]
        return ("seeds", where, self.content, self.inputs.compiler,
                self.inputs.named("tests/test_differential.py", "tests/fuzz_gen.py", "tests/shadow.py", "tests/sources.py", "tests/__init__.py", *sorted(migrate)))

    def build(self):
        self.note("== بناء الحزمة")
        began = time.time()
        ok, how = True, ""
        if self.options.bundle:
            self.bundle = os.path.abspath(self.options.bundle)
            how = "حزمة معطاة"
        else:
            out = os.path.join(REPO, "build", "gate", self.commit[:7])
            self.bundle = os.path.join(out, "meem-linux-x86_64")
            stamp = os.path.join(out, "gate-content.txt")
            if not self.options.fresh and os.path.exists(stamp) and open(stamp, encoding="utf-8").read().strip() == self.safe_content():
                how = "بُنيت من هذا الإيداع من قبل، ومحتواها لم يتغير"
            else:
                with open(os.path.join(self.logs, "bundle.log"), "w", encoding="utf-8") as log:
                    code = subprocess.run([os.path.join(HERE, "build-bundle-container.sh"), out], stdout=log, stderr=subprocess.STDOUT).returncode
                ok = code == 0
                how = f"خروج البناء {code}"
        if ok:
            self.content = self.safe_content()
            ok = self.content is not None
            if ok and not self.options.bundle:
                with open(os.path.join(self.bundle, "..", "gate-content.txt"), "w", encoding="utf-8") as f:
                    f.write(self.content + "\n")
        version = command_output(os.path.join(self.bundle, "meem"), "--version") if ok else ""
        if ok:
            with open(os.path.join(self.bundle, "bundle-info.json"), encoding="utf-8") as f:
                info = json.load(f)
            if info.get("commit") != self.commit or info.get("dirty"):
                ok, how = False, f"الحزمة من إيداع آخر أو من شجرة معدّلة: {info.get('build')}"
        wall = time.time() - began
        self.note(f"  {'نجحت' if ok else 'فشلت'}  {how}  {version}  الزمن {clock(wall)}")
        self.rows.append(("بناء الحزمة", wall, wall, ok, 0, 1))
        if not ok:
            self.failed.append("بناء الحزمة")
        return ok

    def safe_content(self):
        try:
            return bundle_content(self.bundle)
        except (OSError, ValueError, zipfile.BadZipFile):
            return None

    def accept_unit(self, name, *flags):
        def judge(unit, code):
            with open(unit.log, encoding="utf-8", errors="replace") as f:
                text = f.read()
            items = {}
            if os.path.exists(unit.out):
                with open(unit.out, encoding="utf-8") as f:
                    items = json.load(f)
            failed = re.findall(r"^  فشل  (.{1,160})", text, re.M)
            if code != 0 and not failed:
                failed = [f"{unit.name}: رمز {code}: {text.strip()[-200:]}"]
            return {"ok": code == 0, "failed": failed, "passed": len(re.findall(r"^  نجح  ", text, re.M)), "items": items}
        tree = self.inputs.pick(lambda p: not p.startswith("docs/") and (p in ("scripts/test-bundle.py", "scripts/glibc_floor.py") or not NOT_IN_SUITE.match(p)))
        return Unit(name, [PY, os.path.join(HERE, "test-bundle.py"), self.bundle, "--no-timing", "--out=<out>", *flags],
                    depends=("accept", self.content, tree, command_output("bwrap", "--version")), judge=judge)

    def quick(self):
        """كل فحوص القبول إلا البرامج المرجعية (بعده في خطوتها)، والجزء الأول من البذور، والأمثلة."""
        accept = self.accept_unit("accept-checks", "--programs=none")
        seeds = self.seed_unit(0, [os.path.join(self.bundle, "meem")], self.seed_depends(json.dumps(["host"])))
        life, shapes = self.life_unit(0), self.shape_unit(0)
        examples = Unit("examples", self.shard("test_examples", "test_apps"), depends=("suite", self.suite_inputs()))
        seeds.name, life.name, shapes.name = "seeds-host-part-00", "life-part-00", "shapes-part-00"
        return self.locked(lambda: self.step(
            "quick", "الفحص السريع: القبول، والجزء الأول من البذور، والأمثلة", [seeds, life, accept, shapes, examples],
            count=lambda us, ran, items: f"{accept.result.get('passed', 0)} فحص قبول، {len(examples.result.get('ran', ()))} مثالاً؛ {self.seed_count(items)}"))

    def programs(self):
        """بقية القبول: البرامج المرجعية أربع مرات (الحزمة، وفي حاوية، ومبنيةً، ومبنيةً في حاوية)."""
        n = self.jobs * 2
        units = [self.accept_unit(f"programs-{i}of{n}", f"--programs={i}/{n}") for i in range(n)]
        return self.locked(lambda: self.step(
            "programs", "القبول: البرامج المرجعية بالحزمة أربع مرات", units,
            count=lambda _u, _r, items: " + ".join(str(len(entry["mine"])) for _g, entry in sorted(items.items())) + " برنامجاً"))

    def locked(self, run):
        """مجلد الحزمة للقراءة فقط أثناء الخطوة."""
        subprocess.run(["chmod", "-R", "a-w", self.bundle], check=True)
        try:
            return run()
        finally:
            subprocess.run(["chmod", "-R", "u+w", self.bundle], check=True)

    @staticmethod
    def seed_count(items):
        return "، ".join(f"{group.replace('البذور: ', '')} {len(entry['mine'])}" for group, entry in sorted(items.items()) if "بذور" in group)

    def suite_inputs(self):
        return digest(self.inputs.pick(lambda p: not NOT_IN_SUITE.match(p)), self.inputs.toolchain)

    def suite(self):
        """كل وحدات tests/ إلا test_lifetime (لها خطوتها): أجزاء بأوزانها. والقائمة من الملفات نفسها، فلا يُنسى ملف جديد."""
        names = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(REPO, "tests", "test_*.py")))
        depends = ("suite", self.suite_inputs())
        units = []
        listed = json.loads(output_in_root(PY, "-m", "my_compiler.tests.shard", "--list", *[n for n in names if n != "test_lifetime"]))
        for name in names:
            if name == "test_lifetime":
                continue
            plan = SPLIT.get(name, {})
            if "inside" in plan:                    # اختبارات طويلة تقسم عملها بنفسها (MEEM_PART)
                for target, n in plan["inside"].items():
                    units += [Unit(f"{name}-inside-{target.rsplit('.', 1)[-1][:40]}-{i}of{n}", self.shard(target), {"MEEM_PART": f"{i}/{n}"}, depends=depends) for i in range(n)]
                own = [t[len("my_compiler.tests."):] for t in listed if t.startswith(f"my_compiler.tests.{name}.")]
                rest = [t for t in own if t not in plan["inside"]] if name not in plan["inside"] else []
                if rest:
                    units.append(Unit(f"{name}-rest", self.shard(*rest), depends=depends))
            else:
                n = plan.get("parts", 1)
                units += [Unit(f"{name}-{i}of{n}", self.shard(name, part=f"{i}/{n}"), needs=plan.get("needs", 600), depends=depends) for i in range(n)]
        units.sort(key=lambda u: -next((w for k, w in WEIGHT.items() if u.name.startswith(k)), 1))
        return self.step("suite", "المجموعة الكاملة", units, listed, count=lambda _u, ran, _i: f"{len(set(ran))} اختباراً")

    def stress(self):
        unit = Unit("test_stress", self.shard("test_stress"), needs=2400, depends=("stress", self.suite_inputs()))
        return self.step("stress", "الاختبارات الثقيلة (مرة ثانية وحدها)", [unit], count=lambda _u, ran, _i: f"{len(ran)} اختباراً")

    def valgrind(self):
        script = os.path.join(HERE, "valgrind-check.sh")
        programs = self.inputs.pick(lambda p: p.startswith("tests/programs/") or p == "scripts/valgrind-check.sh")

        def judge(unit, code):
            folder = os.path.join(self.logs, "valgrind", unit.name)
            read = lambda n: open(os.path.join(folder, n), encoding="utf-8").read().split("\n")[:-1] if os.path.exists(os.path.join(folder, n)) else []
            return {"ok": code == 0, "failed": [f"Valgrind: {x}" for x in read("failed.txt")], "ran": read("seen.txt"), "passed": len(read("passed.txt"))}
        n = self.jobs * 2
        units = [Unit(f"part-{i}", [script, os.path.join(self.logs, "valgrind", f"part-{i}"), self.bundle, f"{i}/{n}"], judge=judge,
                      depends=("valgrind", self.content, programs, self.inputs.valgrind)) for i in range(n)]
        expected = command_output(script, "--list").split("\n")
        return self.step("valgrind", "Valgrind", units, expected,
                         count=lambda us, ran, _i: f"{sum(u.result.get('passed', 0) for u in us)} نجح من {len(ran)} (والبقية لا تُبنى قصداً، أو لها إدخال أو كاشف)")

    def life(self):
        return self.step("life", f"بذور العمر {LIFE_SEEDS} بالحزمة: الخرج، والكاشف، والملف المبني، وValgrind",
                         [self.life_unit(i) for i in range(1, LIFE_PARTS)], count=lambda _u, _r, items: self.seed_count(items))

    def shapes(self):
        return self.step("shapes", f"بذور الأشكال {SHAPE_SEEDS} بالحزمة: مفاتيح مركّبة، ونص مشترك، ووحدات بأسماء متطابقة",
                         [self.shape_unit(i) for i in range(1, SHAPE_PARTS)], count=lambda _u, _r, items: self.seed_count(items))

    def seeds_host(self):
        depends = self.seed_depends(json.dumps(["host"]))
        units = [self.seed_unit(i, [os.path.join(self.bundle, "meem")], depends) for i in range(1, PARTS)]
        return self.step("seeds-host", f"البذور {SEEDS}×{DIFFERENTIAL_TESTS} بالحزمة على الجهاز", units, count=lambda _u, _r, items: self.seed_count(items))

    def seeds_container(self, key):
        image = IMAGES[key]
        name = f"meem-gate-{key}-{os.getpid()}"
        identity = command_output(ENGINE, "image", "inspect", "--format", "{{.Id}}", image)
        if not identity:
            subprocess.run([ENGINE, "pull", "-q", image], capture_output=True)
            identity = command_output(ENGINE, "image", "inspect", "--format", "{{.Id}}", image)
        engine = shutil.which(ENGINE) or ENGINE
        compiler = [engine, "exec", "-i", "<container>", os.path.join(self.bundle, "meem")]
        depends = self.seed_depends(json.dumps([key, identity]))
        units = [self.seed_unit(i, compiler, depends) for i in range(PARTS)]
        step = f"seeds-{key}"
        title = f"البذور {SEEDS}×{DIFFERENTIAL_TESTS} في {image}"
        if any(not self.recall(step, u) for u in units):
            limits = command_output(os.path.join(HERE, "container-limits.sh")).split()
            subprocess.run([ENGINE, "run", "-d", "--rm", "--name", name, "--network=none", *limits, "-v", f"{self.tmp}:{self.tmp}", "-v", f"{self.bundle}:{self.bundle}:ro",
                            image, "sleep", "infinity"], capture_output=True)
            self.containers.append(name)
            self.note(f"  {key}: {' '.join(limits)}  {command_output(ENGINE, 'exec', name, 'ldd', '--version').split(chr(10))[0]}")
        for u in units:
            u.result, u.reused = None, None
            u.real = {"MEEM_COMMAND": u.env["MEEM_COMMAND"].replace("<container>", name)}
        try:
            return self.step(step, title, units, count=lambda _u, _r, items: self.seed_count(items))
        finally:
            subprocess.run([ENGINE, "rm", "-f", "-t", "0", name], capture_output=True)
            if name in self.containers:
                self.containers.remove(name)

    def quiet(self):
        """ينتظر حتى يهدأ الجهاز (المعالجات أقل من 15% مشغولة خمس ثوان)، عشر دقائق على الأكثر."""
        def ticks():
            with open("/proc/stat", encoding="utf-8") as f:
                numbers = [int(x) for x in f.readline().split()[1:]]
            return sum(numbers), numbers[3] + numbers[4]
        deadline = time.time() + 600
        while True:
            total, idle = ticks()
            time.sleep(5)
            total2, idle2 = ticks()
            busy = 1 - (idle2 - idle) / max(1, total2 - total)
            if busy < 0.15 or time.time() > deadline:
                return busy

    def performance(self):
        """مقارنة بحزمة أحدث وسم قبل هذا (قرار المالك 2026-11-14): وحدها، والجهاز هادئ. تراجع في ثلاث دورات يُعاد قياسه بتسع قبل الحكم."""
        here = command_output("git", "describe", "--tags", "--match", "v[0-9]*", "--exact-match", "HEAD")
        tags = [t for t in command_output("git", "tag", "-l", "v[0-9]*", "--sort=-v:refname", "--merged", "HEAD").split() if t != here]
        archive = os.path.join(REPO, "build", "release", f"meem-{tags[0][1:]}-linux-x86_64.tar.xz") if tags else ""
        title = "مقارنة الأداء بالإصدار السابق"
        if not os.path.exists(archive):
            self.note(f"== {title}\n  تُخطَّت: لا أرشيف للإصدار السابق ({tags[0] if tags else 'بلا وسم سابق'})")
            return True
        folder = os.path.join(self.logs, "performance")
        os.makedirs(folder, exist_ok=True)
        old = os.path.join(folder, f"meem-{tags[0][1:]}-linux-x86_64", "meem")
        depends = ("performance", self.content, tags[0], os.path.getsize(archive), self.inputs.pick(lambda p: p.startswith("bench/") or p == "scripts/bench-verdict.py"))
        verdicts = {}

        def judge(rounds):
            def one(unit, code):
                verdict = subprocess.run([PY, os.path.join(HERE, "bench-verdict.py"), os.path.join(folder, f"{rounds}.json")], capture_output=True, text=True)
                verdicts[rounds] = (verdict.stdout.strip().split("\n") or [""])[-1]
                ok = code == 0 and verdict.returncode == 0
                return {"ok": ok, "failed": [] if ok else [verdicts[rounds] or "لا نتيجة"], "verdict": verdicts[rounds]}
            return one

        def unit(rounds):
            return Unit("bench", [PY, os.path.join(REPO, "bench", "compare.py"), "--old", old, "--new", os.path.join(self.bundle, "meem"),
                                  "--old-src", os.path.join(folder, "bench"), "--rounds", str(rounds), "--json", os.path.join(folder, f"{rounds}.json")],
                        depends=depends, judge=judge(rounds))
        began = time.time()
        first = unit(int(os.environ.get("BENCH_ROUNDS", "3")))
        if not self.recall("performance", first):
            subprocess.run(["tar", "-xf", archive, "-C", folder], check=True)
            packed = subprocess.run(["git", "archive", tags[0], "bench"], cwd=REPO, capture_output=True, check=True).stdout
            subprocess.run(["tar", "-x", "-C", folder], input=packed, check=True)
            busy = self.quiet()
            self.note(f"  الجهاز قبل القياس: المعالجات {busy:.0%} مشغولة، والسابق {tags[0]}")
            self.run_units("performance", [first])
            if not first.result["ok"]:
                self.note(f"  {first.result.get('verdict')}: يُعاد القياس بتسع دورات")
                self.quiet()
                first = unit(9)
        timing = subprocess.run([PY, os.path.join(HERE, "test-bundle.py"), self.bundle, "--timing-only"], capture_output=True, text=True, cwd=ROOT)
        with open(os.path.join(folder, "timings.txt"), "w", encoding="utf-8") as f:
            f.write(timing.stdout)
        return self.step("performance", title, [first], count=lambda us, _r, _i: us[0].result.get("verdict", ""), began=began)

    # ------------------------------------------------------------- الكل

    def all_seeds_covered(self):
        """البذور التي جزؤها الأول في الفحص السريع: اتحاده مع خطوته كل بذور النوع، والقائمة هي المطلوبة بعدّها."""
        first = self.items.get("quick", {})
        for step, spec, mark in (("seeds-host", SEEDS, "البذور"), ("life", LIFE_SEEDS, "بذور العمر"), ("shapes", SHAPE_SEEDS, "بذور الأشكال")):
            for group in sorted(g for g in first if g.startswith(mark)):
                rest = self.items.get(step, {}).get(group, {"all": set(), "mine": set()})
                seen, full = first[group]["mine"] | rest["mine"], first[group]["all"] | rest["all"]
                missing = full - seen
                if missing or ("الالتفاف" not in group and len(full) != size(spec)):
                    self.note(f"  التغطية ناقصة: {group}: {len(seen)} من {size(spec)}")
                    self.failed.append(f"تغطية {step}")
                else:
                    self.note(f"  التغطية كاملة: {group}: {len(seen)} من {len(full)}")

    def run(self):
        dirty = command_output("git", "status", "--porcelain")
        if dirty:
            self.note("الشجرة غير نظيفة")
            return 1
        total, available = memory()
        self.note(f"الإيداع: {self.commit[:7]}  البداية: {time.strftime('%Y-%m-%dT%H:%M:%S')}  الحمل: {os.getloadavg()[0]:.2f}  "
                  f"العمليات معاً: {self.jobs} من {os.cpu_count()} أنوية  الذاكرة المتاحة: {available} من {total} م.ب{'  (--fresh)' if self.options.fresh else ''}")
        self.inputs = Inputs()
        self.items = {}
        only = set(self.options.only.split(",")) if self.options.only else None
        wanted = lambda name: only is None or name in only
        if not self.build():
            return self.close(only)
        fast = [("quick", self.quick), ("programs", self.programs)]
        for name, run in fast:
            if wanted(name) and not run():
                self.note("توقفت: لا تُشغَّل الخطوات الطويلة بعد فشل القبول أو الفحص السريع")
                return self.close(only)
        long_steps = [("performance", self.performance), ("suite", self.suite), ("stress", self.stress), ("valgrind", self.valgrind), ("life", self.life), ("shapes", self.shapes),
                      ("seeds-host", self.seeds_host), ("debian", lambda: self.seeds_container("debian")), ("ubuntu", lambda: self.seeds_container("ubuntu"))]
        for name, run in long_steps:
            if wanted(name):
                run()
        if only is None:
            self.note("== تغطية البذور على الجهاز (الجزء الأول في الفحص السريع، والبقية في خطوتها)")
            self.all_seeds_covered()
        if command_output("git", "status", "--porcelain") or command_output("git", "rev-parse", "HEAD") != self.commit:
            self.note("الشجرة تغيّرت أثناء البوابة: لا تُعتمد نتيجتها")
            self.failed.append("الشجرة")
        return self.close(only)

    def close(self, only):
        self.note("\n== الأزمنة")
        for title, wall, work, ok, reused, units in self.rows:
            extra = f"  (عمل الأجزاء مجموعاً {clock(work)})" if units > 1 else ""
            self.note(f"  {clock(wall):>8}  {'نجح' if ok else 'فشل'}  {title}{extra}{f'  محفوظ {reused}/{units}' if reused else ''}")
        self.note(f"  {clock(time.time() - self.started):>8}  المجموع")
        if self.failed:
            self.note("النتيجة: فشلت: " + "، ".join(self.failed))
            code = 1
        elif only:
            self.note(f"النتيجة: نجح ما طُلب وحده ({', '.join(sorted(only))})؛ ليست بوابة كاملة")
            code = 3
        else:
            self.note("النتيجة: نجحت البوابة كاملة")
            code = 0
        return code

    def clean(self, keep):
        for unit in list(self.running):
            self.kill(unit)
        for name in list(self.containers):
            subprocess.run([ENGINE, "rm", "-f", "-t", "0", name], capture_output=True)
        if keep:
            print(f"ملفات الفاشلة: {self.tmp}")
        else:
            shutil.rmtree(self.tmp, ignore_errors=True)


def output_in_root(*command):
    done = subprocess.run(command, capture_output=True, text=True, cwd=ROOT, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    if done.returncode:
        raise SystemExit(done.stderr[-2000:])
    return done.stdout


# تقسيم المجموعة: parts أجزاء من الاختبارات، وinside اختبار واحد طويل يقسم عمله بنفسه (MEEM_PART)، وneeds ذاكرته بالميغابايت
DOC_EXAMPLES = "test_docs.DocumentationExampleTests.test_every_example_runs_and_prints_what_the_page_says"
SPLIT = {
    "test_differential": {"inside": {"test_differential": 4}},
    "test_docs": {"inside": {DOC_EXAMPLES: 4}},
    "test_memory3": {"inside": {"test_memory3": 2}},
    "test_memory": {"parts": 4},
    "test_golden": {"parts": 3},
    "test_stress": {"needs": 2400},
}
# ثوانٍ تقريبية للجزء، للترتيب وحده: الأطول أولاً
WEIGHT = {"test_stress": 175, "test_differential": 95, "test_docs-inside": 90, "test_memory3": 45, "test_memory": 75, "test_second_names": 70, "test_dict_modes": 65,
          "test_std_modules": 64, "test_apps": 62, "test_golden": 50, "test_cli": 33}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs")
    parser.add_argument("bundle", nargs="?")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--only")
    gate = Gate(parser.parse_args())
    code = 1
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        code = gate.run()
    finally:
        gate.clean(keep=code == 1)
    return code


if __name__ == "__main__":
    sys.exit(main())
