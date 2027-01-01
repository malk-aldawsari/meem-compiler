# my_compiler/migrate.py
"""
meem migrate file.me ... [--from 0.21|0.22|0.22.1|0.23|0.24] [--dry-run]  (0.22.1): ينقل البرنامج إلى صيغة هذا الإصدار في مكانه.

المحوّلات نفسها (scripts/migrate_0_23.py، ومعه لما قبله migrate_0_22.py وmigrate_0_22_1.py)، وفوقها ما يلزم من يستعمل الحزمة وحدها:
  * ما يستورده الملف من ملفات المستخدم يُنقل معه: كلها أو لا شيء.
  * لا يُكتب شيء إن لم يُترجم الناتج؛ يُطبع ما بقي بموضعه وتلميحه، فيُصلح في الأصل ويُعاد الأمر.
  * الأصل يُحفظ في file.me.bak قبل الكتابة. ووجوده يمنع التشغيل مرتين: محوَّلة مرتين يتغير خرجها.
"""
import os
import re
import shutil
import sys

from .modules import EXTENSION, PROJECT_LIB_DIR, stdlib_dir
from .scripts import migrate_0_22, migrate_0_22_1, migrate_0_23

FROM = ("0.21", "0.22", "0.22.1", "0.23", "0.24")
# صيغة 0.23 وما بعدها هي صيغة هذا الإصدار: لا يُكتب فيها شيء، ويُقال ما تغيّر معناه بلا خطأ ترجمة
LIKE_TODAY = ("0.23", "0.24")
NEW_WORDS = re.compile(r"^\s*pub |\biferr:\s*$|(?:^\s*|=\s*|\breturn )try \w", re.M)
FRACTION = re.compile(r"\bparse\(.*,\s*f(?:32|64)\)")
BACKUP = ".bak"
IMPORT = re.compile(r'^import[ \t]+(?:"([^"\n]+)"|([^\W\d]\w*))', re.M)
# ما لا يقوله هذا الإصدار إلا لبرنامج كُتب قبل 0.22: الاسم بلا وحدته، والكتابة على list أو map، وfree لما لا يُحرَّر
OLD_MESSAGES = re.compile(r"belongs to the module|is a (?:list|map), and a (?:list|map) never changes|is freed by itself\. remove this line|"
                          r"'!' was|write 'not|does not hold 'free_(?:stack|queue|set)'")
SPACED = re.compile(r"\bprint\([^)\n]*,")
# ما تغيّر خرجه في 0.22.1: مسافة بين قيم fs.write وread_line وwith
SPACED_LATER = re.compile(r"\bfs\.write(?:_line)?\([^,\n]*,[^,\n]*,|\bread_line\([^)\n]*,|\berror\.\w+ with [^\n]*,")


class Problem(Exception):
    """خطأ في الأمر نفسه: رمز الخروج 1."""


def read(path):
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except UnicodeDecodeError:
        raise Problem(f"{path} is not UTF-8 text")
    except OSError as e:
        raise Problem(f"cannot read {path}: {e.strerror}")


def imported_files(path, text):
    """ملفات المستخدم التي يستوردها الملف (لا الوحدات القياسية)."""
    here = os.path.dirname(path)
    for quoted, name in IMPORT.findall(text):
        target = (quoted or name) + ("" if (quoted or name).endswith(EXTENSION) else EXTENSION)
        if name and os.path.isfile(os.path.join(stdlib_dir(), target)):
            continue
        for folder in (here, os.path.join(here, PROJECT_LIB_DIR)):
            if os.path.isfile(os.path.join(folder, target)):
                yield os.path.normpath(os.path.join(folder, target))
                break


def collect(paths):
    """[(المسار، نصه)]: كل ملف بعد ما يستورده. والمستورَد الذي له نسخة احتياطية نُقل مع برنامج آخر، فيبقى كما هو."""
    found, seen = [], set()

    def add(path):
        key = os.path.realpath(path)
        if key in seen:
            return
        seen.add(key)
        text = read(path)
        for other in imported_files(path, text):
            if not os.path.exists(other + BACKUP) or other in paths:
                add(other)
        found.append((path, text))
    for path in paths:
        if not path.endswith(EXTENSION):
            raise Problem(f"{path}: migrate takes {EXTENSION} files")
        add(path)
    return found


def looks_old(files):
    """هل كُتب البرنامج قبل 0.22؟"""
    for path, text in files:
        if migrate_0_22.negations(text) != text:
            return True
        errors, _program = migrate_0_22.analyzed(path, migrate_0_23.convert(path, text)[0])
        if any(OLD_MESSAGES.search(e.message) for e in errors):
            return True
    return False


def check_today(files, source):
    """برنامج من 0.23 أو 0.24: رمز الخروج."""
    left = []
    for path, text in files:
        migrate_0_22.OVERLAYS[os.path.realpath(path)] = text.replace("\r\n", "\n")
    for path, text in files:
        errors, _program = migrate_0_22.analyzed(path, text.replace("\r\n", "\n"))
        left += [(path, e) for e in errors if getattr(e, "path", None) in (None, os.path.abspath(path), path)]
    print(f"written for {source}: the syntax is that of this version, so there is nothing to rewrite")
    for path, e in left:
        code = (text_of(files, path).split("\n") + [""] * (e.line or 0))[max(0, (e.line or 1) - 1)].strip()
        print(f"\n{path}{f':{e.line}' if e.line else ''}: {code}\n  {'[' + e.id + '] ' if getattr(e, 'id', None) else ''}{e.message}" + (f"\n  hint: {e.hint}" if e.hint else ""))
    for path, text in files:
        for number, line in enumerate(text.split("\n"), 1):
            if FRACTION.search(line.split("//")[0]):
                print(f"look at {path}, line {number}: parse of a fraction refuses nan and inf since 0.25.0. they were accepted before")
        for name in os.listdir(os.path.dirname(os.path.abspath(path))) if source == "0.23" else ():
            if name.endswith(EXTENSION) and os.path.isfile(os.path.join(stdlib_dir(), name)) and re.search(rf"^import[ \t]+{re.escape(name[:-len(EXTENSION)])}\b", text, re.M):
                print(f"look at {path}: import {name[:-len(EXTENSION)]} takes {name} beside it since 0.24.0, and took the standard module before")
    return 2 if left else 0


def text_of(files, path):
    return next(text for p, text in files if p == path)


def convert_all(files, source):
    """({المسار الحقيقي: النص الجديد}، [(المسار، السطر) زادت فيه مسافة]، [(المسار، خطأ لا يحوّله)]). والمستورَد قبل مستورِده فيراه محوَّلاً."""
    done, notes, left = migrate_0_22.OVERLAYS, [], []
    for path, text in files:
        new = text.replace("\r\n", "\n")
        if source == "0.21":
            new = migrate_0_22.negations(new)               # بعدها يُقرأ كبرنامج من 0.22
        new, rest, _notes = migrate_0_23.convert(path, new, spaced=source == "0.22.1")
        left += [(path, e) for e in rest]
        steps = ([migrate_0_22.convert] if source == "0.21" else []) + ([migrate_0_22_1.convert] if source != "0.22.1" else [])
        for convert in steps:
            new, _left, spaces = convert(path, new)
            notes += [(path, line) for line in spaces]
        new = migrate_0_23.in_place(new)
        done[os.path.realpath(path)] = new
    for path, _text in files:                               # بعد أن صحّت كلها تُعرف الأنواع
        done[os.path.realpath(path)] = migrate_0_23.plain_text(path, done[os.path.realpath(path)])
    return done, notes, left


def original_line(path, files, code):
    """رقم السطر في الأصل إن كان نصه فيه مرة واحدة، وإلا None."""
    lines = [line.strip() for line in next(text for p, text in files if p == path).split("\n")]
    return lines.index(code) + 1 if code and lines.count(code) == 1 else None


def write_all(files, done):
    changed = [(path, text) for path, text in files if done[os.path.realpath(path)] != text.replace("\r\n", "\n")]
    for path, _text in changed:
        shutil.copy2(path, path + BACKUP)
    for path, text in changed:
        new = done[os.path.realpath(path)]
        if "\r\n" in text:
            new = new.replace("\n", "\r\n")
        with open(path + ".new", "w", encoding="utf-8", newline="") as f:
            f.write(new)
        shutil.copymode(path, path + ".new")
        os.replace(path + ".new", path)
    return [path for path, _text in changed]


def migrate(paths, source=None, dry=False):
    """رمز الخروج: 0 نجح، و2 بقي ما يُصلح باليد ولم يُكتب شيء."""
    if not paths:
        raise Problem("migrate needs the source file. For example: meem migrate main.me")
    if source not in (None, *FROM):
        raise Problem(f"--from takes the version the program was written for: {', '.join(FROM)}, not '{source}'")
    files = collect(paths)
    for path, _text in files:
        if os.path.exists(path + BACKUP):
            raise Problem(f"{path} was migrated before (its original is {path + BACKUP}), and a second time would change its output. "
                          f"To run it again, put the original back, or remove {path + BACKUP}")
    migrate_0_22.OVERLAYS.clear()
    if source in LIKE_TODAY:
        return check_today(files, source)
    if source is None and any(NEW_WORDS.search(text) for _path, text in files):
        return check_today(files, "0.23 or 0.24")
    known, source = source, source or ("0.21" if looks_old(files) else "0.22.1")
    print(f"written for {source}" + ("" if known else " (guessed from its text; to say it yourself:  --from 0.21, --from 0.22 or --from 0.22.1)"))
    if source != "0.21" and not known:
        if any(SPACED.search(text) for _path, text in files):
            print("note: print puts a space between its values since 0.22.0. If this program was written for 0.21, use  --from 0.21")
        if any(SPACED_LATER.search(text) for _path, text in files):
            print("note: fs.write, fs.write_line, read_line and the values after 'with' put a space between them since 0.22.1. "
                  "If this program was written for 0.22.0, use  --from 0.22")
    done, notes, by_hand = convert_all(files, source)
    left = [(path, done[os.path.realpath(path)].split("\n"), e) for path, e in by_hand]
    for path, _text in files:
        text = done[os.path.realpath(path)]
        errors, _program = migrate_0_22.analyzed(path, text)
        if not by_hand:             # ما يتبع موضعاً لم يُحوَّل ليس خبراً ثانياً
            left += [(path, text.split("\n"), e) for e in errors]
    if left:
        print(f"\nnothing was written: {len(left)} place{'s need' if len(left) > 1 else ' needs'} a decision of yours. "
              "Change the original there, then run the command again:")
        for path, lines, e in left:
            code = lines[e.line - 1].strip() if e.line and 1 <= e.line <= len(lines) else ""
            number = getattr(e, "original", None) or original_line(path, files, code)
            print(f"\n{path}{f':{number}' if number else ''}: {code}\n  {'[' + e.id + '] ' if getattr(e, 'id', None) else ''}{e.message}" + (f"\n  hint: {e.hint}" if e.hint else ""))
        return 2
    if dry:
        for path, text in files:
            new = done[os.path.realpath(path)]
            print(f"{path}: " + ("nothing to change" if new == text.replace("\r\n", "\n") else "would change"))
    else:
        changed = write_all(files, done)
        for path, _text in files:
            print(f"{path}: " + (f"changed; the original is {path + BACKUP}" if path in changed else "nothing to change"))
    for path, text in files:
        if done[os.path.realpath(path)] != text.replace("\r\n", "\n"):
            for line in migrate_0_23.parse_calls(done[os.path.realpath(path)]):
                print(f"look at {path}, line {line}: {migrate_0_23.PARSE_NOTE}")
    for path, line in notes:
        print(f"look at {path}, line {line}: a list, a struct or an optional value there is printed with one more space beside it")
    return 0


def main(argv):
    paths, source, dry = [], None, False
    index = 0
    try:
        while index < len(argv):
            arg = argv[index]
            if arg == "--from" or arg.startswith("--from="):
                if "=" not in arg:
                    index += 1
                source = arg.partition("=")[2] if "=" in arg else argv[index] if index < len(argv) else ""
            elif arg == "--dry-run":
                dry = True
            elif arg.startswith("-"):
                raise Problem(f"migrate does not take '{arg}'. It takes files, --from {FROM[0]} (or {', '.join(FROM[1:])}), and --dry-run")
            else:
                paths.append(arg)
            index += 1
        return migrate(paths, source, dry)
    except Problem as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
