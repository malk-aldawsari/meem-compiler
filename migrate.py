# my_compiler/migrate.py
"""
meem migrate file.me ... [--from 0.21|0.22] [--dry-run]  (0.22.1): ينقل البرنامج إلى صيغة هذا الإصدار في مكانه.

المحوّلان نفسهما (scripts/migrate_0_22.py ثم scripts/migrate_0_22_1.py)، وفوقهما ما يلزم من يستعمل الحزمة وحدها:
  * ما يستورده الملف من ملفات المستخدم يُنقل معه: كلها أو لا شيء.
  * لا يُكتب شيء إن لم يُترجم الناتج؛ يُطبع ما بقي بموضعه وتلميحه، فيُصلح في الأصل ويُعاد الأمر.
  * الأصل يُحفظ في file.me.bak قبل الكتابة. ووجوده يمنع التشغيل مرتين: محوَّلة مرتين يتغير خرجها.
"""
import os
import re
import shutil
import sys

from .modules import EXTENSION, PROJECT_LIB_DIR, stdlib_dir
from .scripts import migrate_0_22, migrate_0_22_1

FROM = ("0.21", "0.22")
BACKUP = ".bak"
IMPORT = re.compile(r'^import[ \t]+(?:"([^"\n]+)"|([^\W\d]\w*))', re.M)
# ما لا يقوله هذا الإصدار إلا لبرنامج كُتب قبل 0.22: الاسم بلا وحدته، والكتابة على list أو map، وfree لما لا يُحرَّر
OLD_MESSAGES = re.compile(r"belongs to the module|is a (?:list|map), and a (?:list|map) never changes|is freed by itself\. remove this line|"
                          r"'!' was|write 'not|does not hold 'free_(?:stack|queue|set)'")
SPACED = re.compile(r"\bprint\([^)\n]*,")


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
        errors, _program = migrate_0_22.analyzed(path, text)
        if any(OLD_MESSAGES.search(e.message) for e in errors):
            return True
    return False


def convert_all(files, old):
    """({المسار الحقيقي: النص الجديد}، [(المسار، السطر) زادت فيه مسافة]). والمستورَد قبل مستورِده فيراه محوَّلاً."""
    done, notes = migrate_0_22.OVERLAYS, []
    for path, text in files:
        new = text.replace("\r\n", "\n")
        steps = ([migrate_0_22.convert] if old else []) + [migrate_0_22_1.convert]
        for convert in steps:
            new, _left, spaces = convert(path, new)
            notes += [(path, line) for line in spaces]
        done[os.path.realpath(path)] = new
    return done, notes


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
        raise Problem(f"--from takes the version the program was written for: {' or '.join(FROM)}, not '{source}'")
    files = collect(paths)
    for path, _text in files:
        if os.path.exists(path + BACKUP):
            raise Problem(f"{path} was migrated before (its original is {path + BACKUP}), and a second time would change its output. "
                          f"To run it again, put the original back, or remove {path + BACKUP}")
    migrate_0_22.OVERLAYS.clear()
    old = source == "0.21" if source else looks_old(files)
    print(f"written for {'0.21' if old else '0.22'}" + ("" if source else " (guessed from its text; to say it yourself:  --from 0.21  or  --from 0.22)"))
    if not old and not source and any(SPACED.search(text) for _path, text in files):
        print("note: print puts a space between its values since 0.22.0. If this program was written for 0.21, use  --from 0.21")
    done, notes = convert_all(files, old)
    left = []
    for path, _text in files:
        text = done[os.path.realpath(path)]
        errors, _program = migrate_0_22.analyzed(path, text)
        left += [(path, text.split("\n"), e) for e in errors]
    if left:
        print(f"\nnothing was written: {len(left)} place{'s need' if len(left) > 1 else ' needs'} a decision of yours. "
              "Change the original there, then run the command again:")
        for path, lines, e in left:
            code = lines[e.line - 1].strip() if e.line and 1 <= e.line <= len(lines) else ""
            print(f"\n{path}: {code}\n  {'[' + e.id + '] ' if getattr(e, 'id', None) else ''}{e.message}" + (f"\n  hint: {e.hint}" if e.hint else ""))
        return 2
    if dry:
        for path, text in files:
            new = done[os.path.realpath(path)]
            print(f"{path}: " + ("nothing to change" if new == text.replace("\r\n", "\n") else "would change"))
    else:
        changed = write_all(files, done)
        for path, _text in files:
            print(f"{path}: " + (f"changed; the original is {path + BACKUP}" if path in changed else "nothing to change"))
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
                raise Problem(f"migrate does not take '{arg}'. It takes files, --from 0.21 (or 0.22), and --dry-run")
            else:
                paths.append(arg)
            index += 1
        return migrate(paths, source, dry)
    except Problem as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
