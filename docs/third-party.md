# ما تضمّه حزمة ميم من أطراف أخرى

جرد كل ما يدخل حزمة لينكس x86_64 (`meem-0.9.1-linux-x86_64`، وكذلك 0.8.0 و0.9.0 عدا ملفي رخصة ميم)، برخصته ومصدره. المرجع
الملزم داخل الحزمة نفسها: الملف `NOTICE` ونصوص الرخص في `licenses/`، ويكتبهما `scripts/write_notice.py` منسوخةً من المصادر
التي بُنيت منها الحزمة (لا نصاً مكتوباً باليد)، ويتحقق `scripts/test-bundle.py` (الفحص 5ب) أن لكل مكتبة مضمَّنة فعلاً سطراً
فيه، وأن كل ملف يشير إليه موجود وغير فارغ. هذه الوثيقة شرح له، لا بديل عنه.

**ميم نفسها** (المجمّع وأدواته ومكتبته القياسية، ومحرر ميم، واللغة ووثائقها): **Apache License 2.0** منذ
2026-12-12 بقرار المالك (وقبلها رخصة ميم 1.0)، نصّها في جذر المستودع [`LICENSE`](../LICENSE) و[`LICENSE.en`](../LICENSE.en)
(نصّهما واحد)، ومعها [`NOTICE`](../NOTICE) («Copyright 2026 Malk Aldawsari»). تُنسخ كما هي إلى جذر كل حزمة منذ 0.9.1
(`write_notice.py`، ويفحصها `test-bundle.py` في 5ب بالبايتات)، وحزمة 0.9.0 نفسها بُنيت قبلها فليستا فيها. والرخصة لا
تغيّر رخص الأطراف الأخرى المذكورة هنا، ولا تمنح حقاً في الاسم والشعار (المادة 6 منها،
[`TRADEMARKS.md`](../TRADEMARKS.md)). والجرد الإنجليزي الموجز في [`THIRD_PARTY.md`](../THIRD_PARTY.md). التواصل وطلب
الأذونات: meemlang@outlook.sa.

## 1. ما يُشغّل المجمّع

| المكوّن | النسخة | الرخصة | المصدر | في الحزمة | نص الرخصة |
|---|---|---|---|---|---|
| Python (المفسّر ومكتبته القياسية) | 3.10.12 | PSF-2.0 | حزمة Ubuntu 22.04 (`python3`، `libpython3.10`) في حاوية البناء | `_internal/libpython3.10.so.1.0`، `_internal/base_library.zip` وما يلزم من المكتبة | `licenses/Python-LICENSE.txt` |
| llvmlite | 0.49.0 | BSD-2-Clause | PyPI (`pip install llvmlite==0.49.0`) | `_internal/llvmlite/` | `licenses/llvmlite-LICENSE` |
| LLVM (داخل مكتبة llvmlite المشتركة) | كما في llvmlite 0.49.0 | Apache-2.0 مع استثناءات LLVM | ضمن عجلة llvmlite | `_internal/llvmlite/binding/libllvmlite.so` | `licenses/llvmlite-LICENSE.thirdparty` |
| PyInstaller (محمِّل الإقلاع ووقت تشغيله) | 6.22.3 | GPL-2.0-or-later مع استثناء التوزيع (البرنامج المحزوم بأي رخصة)؛ ملفات وقت التشغيل Apache-2.0 | PyPI | المنفِّذ `meem` ونواة `_internal` | `licenses/pyinstaller-COPYING.txt` |

## 2. مكتبات مشتركة من نظام البناء (Ubuntu 22.04)

جمعها PyInstaller لأن بايثون أو llvmlite يربطان بها، بنسخة حزمة Ubuntu 22.04 وقت البناء.

| الملف | الحزمة | الرخصة | نص الرخصة |
|---|---|---|---|
| `libexpat.so.1` | libexpat1 | MIT | `licenses/libexpat1-copyright.txt` |
| `libffi.so.8` | libffi8 | MIT (رخصة libffi) | `licenses/libffi8-copyright.txt` |
| `libz.so.1` | zlib1g | Zlib | `licenses/zlib1g-copyright.txt` |
| `libstdc++.so.6` | libstdc++6 (GCC) | GPL-3.0-or-later مع استثناء مكتبات التشغيل لـ GCC | `licenses/libstdc++6-copyright.txt` |
| `libgcc_s.so.1` | libgcc-s1 (GCC) | كذلك | `licenses/libgcc-s1-copyright.txt` |
| `libatomic.so.1` | libatomic1 (GCC) | كذلك | `licenses/libatomic1-copyright.txt` |

**مكتبة C للنظام (glibc) غير مضمَّنة**: تُستعمل نسخة النظام الذي تعمل عليه الحزمة (2.35 أو أحدث).

## 3. سلسلة الربط لـ `meem build` (في `_internal/my_compiler/toolchain/`)

ينزّلها `scripts/fetch-toolchain.sh` بتجزئة SHA-256 مثبتة فيه، ويُكتب ما نُزّل في `toolchain/VERSIONS`.

| المكوّن | النسخة | الرخصة | المصدر | نص الرخصة |
|---|---|---|---|---|
| mold (الرابط) | 2.34.1 | MIT | `https://github.com/rui314/mold/releases/download/v2.34.1/mold-2.34.1-x86_64-linux.tar.gz` | `licenses/toolchain-mold-LICENSE` |
| ما في mold من أطراف أخرى | كما في mold 2.34.1 | mimalloc: MIT؛ rust-demangle: MIT؛ oneTBB: Apache-2.0؛ xxhash: BSD-2-Clause؛ zlib: Zlib؛ zstd: BSD | داخل ملف mold التنفيذي | `licenses/toolchain-mold-LICENSE.third-party` |
| musl (مكتبة C الساكنة التي تُربط في الملفات المبنية) | 1.2.5-r4 (Alpine 3.20، `musl-dev`) | MIT | `https://dl-cdn.alpinelinux.org/alpine/v3.20/main/x86_64/musl-dev-1.2.5-r4.apk`، ونسخة احتياطية في إصدار `toolchain-musl-1.2.5-r4` من هذا المستودع. ونص الرخصة ملف `COPYRIGHT` في `https://musl.libc.org/releases/musl-1.2.5.tar.gz` | `licenses/toolchain-musl-COPYRIGHT` |
| mimalloc (مخصّص الذاكرة الذي يُربط في الملفات المبنية، منذ 0.24.0) | 2.5.6 | MIT | مصدره المنشور `v2.5.6` بتجزئة SHA-256 مثبتة في `scripts/build-native.sh`، ويُبنى منه `native/native.o` (ومعه دوال الذاكرة من `native/mem.c`، وهي من ميم). التجزئة في `native/native.o.sha256`، و`scripts/build-native.sh --check` يعيد البناء ويقارن | `licenses/toolchain-mimalloc-LICENSE` |
| libatomic (يحتاجها mold) | `libatomic.so.1.2.0` | GPL-3.0-or-later مع استثناء مكتبات التشغيل لـ GCC | من نظام البناء | `licenses/toolchain-libatomic1-copyright.txt` |

## 4. ما يدخل الملف الذي يبنيه `meem build`

الملف التنفيذي الساكن فيه من الأطراف الأخرى **أجزاء من musl** و**mimalloc** (منذ 0.24.0) وحدهما (ونقطة البدء يولّدها المجمّع). رخصتهما MIT: يكفي إبقاء
إشعاري حقوقهما عند توزيع الملف المبني؛ نصهما `licenses/toolchain-musl-COPYRIGHT` و`licenses/toolchain-mimalloc-LICENSE`. لا شيء من بايثون ولا llvmlite ولا LLVM ولا
mold في الملف المبني. والبناء الحركي (`--dynamic`) يربط بمكتبة C للنظام، وليس فيه أي منهما.

## 5. ما ليس في الحزمة

- أدوات البناء وحدها: patchelf (`0.19.1.0`، يعدّل مسارات المكتبات أثناء البناء ولا يُضمَّن)، وbinutils وgit وcurl في
  حاوية البناء.
- **خط Cairo** (SIL Open Font License 1.1): ليس في حزمة المجمّع؛ هو في محرر ميم
  (ونص رخصته `src/fonts/Cairo-OFL.txt` في مستودع المحرر) وفي الموقع.
- صورة الملعب (`playground/image/`، FROM scratch) تضم الحزمة نفسها ومكتبات C التي تحتاجها من نظام المضيف؛ جردها
  ورخصها عند نشر الملعب (لم يُنشر).

## 6. ما يجب عند كل إصدار

1. `scripts/write_notice.py` يعيد كتابة `NOTICE` و`licenses/` من الحزم المثبتة فعلاً (يستدعيه `build-bundle.sh`).
2. `test-bundle.py` يفشل إن ضُمّنت مكتبة بلا سطر في `NOTICE`.
3. تغيير mimalloc أو `native/mem.c` يُبنى بـ`scripts/build-native.sh`، ويُودَع الكائن وتجزئته معاً.
4. تغيير نسخة mold أو musl أو llvmlite أو PyInstaller يُحدَّث هنا وفي `fetch-toolchain.sh` و`build-bundle.sh`.
