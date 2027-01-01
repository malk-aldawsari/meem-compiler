# روابط تعرف أن صاحبها مات: `target Unit link` و`parent Folder link of children`

وثيقة تصميم، بلا تنفيذ (2027-01-01، على 0.25.0). الفكرة للمالك: الحقل إما يملك الشيء وإما يعرفه فقط. `link` لا يملك، ويصير `nil` حين يموت الهدف. و`link of children` الطرف الآخر من `children`، يحدّثه المجمّع.

**ما جُرّب:** نموذج C للكلفة (القسم 2)، والبرامج بميم 0.25 (القسم 10)، والأمثلة الموسومة «جُرّب». وكل ما كُتب بـ`link` متخيَّل و**غير مجرَّب**. والأرقام على Intel i3-8130U، وسيط ثلاث مرات، والجهاز هادئ في أولها.

## التوصية

**لا ننفّذ نموذجاً. نكتفي بـ`collections.Slots`، ونسدّ ثغرتين فيها، ونضيف فوقها شيئين صغيرين:**
1. **إصلاح `Slots`** (أدناه): ترتيب `items` باليد يجعل المقبض يصل إلى غير صاحبه، ومقبض من حاوية يُقبل في أخرى.
2. **اسم لشيء في مكانه**، من [design-name-in-place.md](design-name-in-place.md)، ومعه صيغة المقبض: `unit = &world.units[shot.target] ifnil:`.
3. **`collections.Tree[T]`**: الأب والأولاد تحدّثهما المكتبة، لا اللغة.

**السبب.** الفكرة جميلة للقارئ، وكلفتها في السرعة مقبولة. لكن `shot.target.health -= 5` يكتب في شيء لا يظهر في السطر ولا في التوقيع أنه يتغير. وميم كلها مبنية على عكس ذلك: **اسمان مختلفان شيئان مختلفان**. على هذا يقوم قفل الحلقة، و`&` بلا فحص،
وقراءة المعامل الواسع بلا نسخ، و«`&` عند النداء تقول إن هذا يتغير». الرابط الذي يصل إلى هدفه مباشرة يهدم الأربعة معاً (القسم 11، 1 إلى 5). يمكن سدّها بتحليل للبرنامج كله، فتصير أخطاء الترجمة عن دوال بعيدة لا يراها الكاتب. وما يكسبه المبرمج مقابل ذلك
قليل: اللعبة 51 سطراً بدل 56، والنافذة 50 بدل 51. والكسب الحقيقي في الشجرة وحدها، 30 بدل 56، ومكتبة شجرة تعطي أقل منه: 19 سطراً (جُرّبت)، وترفض نقل المجلد إلى داخل نفسه، والرابط لا يرفضه.

فالتصميم **ليس سيئاً، لكنه ليس لهذه اللغة**. يصلح حيث كل شيء كائن بعنوان ثابت ويُقبل أن يتغير من أي مكان.

## 1. ما سبقها

| | ما فيه | ما ليس فيه |
|---|---|---|
| [Argentum](https://habr.com/en/articles/751630) ([المستودع](https://github.com/karol11/argentum)) | **أقربها إلى الجزء الأول.** لغة مترجمة بلا جامع قمامة: الحقل يملك وحده، أو `&T` يعرف ولا يملك، ولا يُقرأ إلا بعد فحص. والنسخ يُبقي الروابط الداخلية داخلية | الهدف كائن مستقل لا عنصر يسكن قائمته. وعند القراءة يُحمى الهدف بعدّاد (كما يصف كاتبها). ولم أجد فيها أباً يُحدَّث وحده |
| [Vale](https://vale.dev/guide/references) | `&&` ضعيفة تصير فارغة حين يموت هدفها، ولا تُقرأ إلا بـ`lock`. و[مراجع بجيل](https://vale.dev/blog/generational-references) يُفحص عند القراءة | لا طرف آخر يُحدَّث |
| [Swift weak](https://mikeash.com/pyblog/friday-qa-2017-09-22-swift-4-weak-references.html) | `weak var parent` تصير `nil`، وجدول جانبي لما له روابط ضعيفة وحده | فوق عدّ مراجع، والأب يُكتب باليد |
| [Qt QPointer](https://doc.qt.io/qt-6/qpointer.html) | مؤشر يُفرَّغ حين يموت الكائن، وشجرة `QObject` تحفظ الأب | مكتبة C++، وللـ`QObject` وحده |
| [RelJ](https://www.cl.cam.ac.uk/techreports/UCAM-CL-TR-642.html) (Bierman وWren، 2005) | العلاقة نفسها في اللغة: تُعرَّف وتُخزَّن ولها حقول | نموذج نظري فوق Java، فوق جامع قمامة |
| [Core Data](https://developer.apple.com/library/archive/documentation/Cocoa/Conceptual/CoreData/HowManagedObjectsarerelated.html) | **أقربها إلى الجزء الثاني**: علاقة وعكسها، تغيير أحدهما يغيّر الآخر، والحذف يُفرّغ (Nullify) | إطار وقت التشغيل لا لغة |
| [Bevy](https://docs.rs/bevy/latest/bevy/ecs/relationship/trait.Relationship.html) | `ChildOf` هو الأصل و`Children` تُحدَّث منه وحدها، وحذف الأب يحذف الأولاد | الأشياء أرقام في عالم واحد، والتحديث وقت التشغيل |
| [Flecs](https://github.com/SanderMertens/flecs/blob/master/docs/EntitiesComponents.md) | رقم ونسخة، و[ما يحدث عند موت الهدف](https://github.com/SanderMertens/flecs/blob/master/docs/ComponentTraits.md) | النسخة 24 بتاً وتدور: وثائقه تقول إن مقبضاً قديماً يحيا بعد 16,777,216 إعادة |
| [Umple](https://link.springer.com/doi/10.1007/978-3-319-00948-3_9)، وEMF | يولّدان كود الطرفين من تعريف العلاقة | مولّدات كود |
| [Group borrowing](https://verdagon.dev/blog/group-borrowing) | متى يبطل المرجع: حين يُحذف ما قد يكون فيه، لا حين يتغير | لا روابط تصير فارغة |
| [slotmap](https://docs.rs/slotmap/) في Rust | ما هي `Slots` | مكتبة |

**ما الجديد فعلاً؟** الجزء الأول ليس جديداً: Argentum وVale سبقا إليه. والجزء الثاني معروف في أطر البيانات. والجمع بينهما في لغة مترجمة، **وعناصرها تسكن القائمة نفسها وتنتقل معها**، وطرفها الآخر يعرفه المجمّع من ملكية القائمة: **لم أجده**. بحثت في ما سبق وفي Goose وInko، ولم
أبحث في أوراق قواعد البيانات الكائنية، فقد يكون فيها.

## 2. التمثيل والكلفة

**المختار: بطاقة لكل هدف.** النوع الذي يشير إليه `link` في مكان من البرنامج (والمجمّع يعرف ذلك كله عند الترجمة) يحمل كل شيء منه رقم بطاقة (4 بايت). والبطاقات في جدول واحد للنوع: `{العمر، العنوان}`. والرابط ثمانية بايتات: رقم البطاقة والعمر. ولا عدّاد: البطاقة التي مات صاحبها يزيد عمرها
وتُعطى لغيره، فالرابط القديم يرى عمراً آخر فهو `nil`.

ومن ينقل الشيء من مكانه يكتب عنوانه الجديد في بطاقته: نمو القائمة، و`sort`، و`swap`، و`remove` من الوسط، وكل نقل إلى متغير أو دالة. والنوع الذي لا يشير إليه أحد لا بطاقة له ولا يدفع شيئاً.

**لماذا لا غيره؟** عنوان مباشر مع قائمة بمن يشيرون: القراءة أرخص، والنقل يمرّ على كل رابط. وعناصر مستقلة بعنوان ثابت (كـVale وSwift): لا كلفة للنقل، لكن كل قائمة `dynlist[Unit]` تصير قائمة عناوين، فالمرور عليها أبطأ (ثلاث مرات في قائمة من مليون)، ويدفعه من لا يقرأ رابطاً واحداً.

نانوثانية للعملية، والشيء 64 بايت. «عنوان» مؤشر عادي بلا أمان، وهو الحد الأدنى:

| العملية | العدد | عنوان | Slots | **link** | عناصر مستقلة |
|---|---|---|---|---|---|
| قراءة هدف عشوائي | ألف | 0.9 | 2.4 | **2.0** | 2.1 |
| | 100 ألف | 8.9 | 32 | **27** | 19 |
| | مليون | 18 | 43 | **40** | 28 |
| مرور على القائمة، لكل عنصر | مليون | 5.8 | 5.8 | **5.8** | 19 |
| نمو القائمة، لكل عنصر | ألف | 2.0 | 2.0 | **3.2** | 0.1 |
| | مليون | 6.5 | 6.5 | **17** | 0.9 |
| `sort`، لكل عنصر | 100 ألف | 300 | 295 | **321** | 324 |
| `remove` من الوسط مع حفظ الترتيب | ألف | 379 | 14 (بلا ترتيب) | **630** | 53 |
| | 100 ألف | 152,000 | 109 (بلا ترتيب) | **412,000** | 13,500 |
| `swap` | ألف | 4.6 | 7.8 | **7.8** | 1.3 |
| | مليون | 87 | 297 | **297** | 27 |
| الموت | ألف | 0 | 1.1 | **1.1** | 1.1 |
| | مليون | 0 | 23 | **23** | 237 |

- **القراءة** كـ`Slots` أو أسرع بقليل: خطوة أقل. وفي الاثنين ضعفان إلى ثلاثة ونصف من مؤشر عادي.
- **النمو مرتان إلى ثلاث، و`remove` من الوسط مرتان إلى ثلاث.** ويدفعهما كل من له قائمة من هذا النوع، ولو كتب الرابط غيره في وحدة أخرى.
- عمودا `swap` و`death` لـ`Slots` أُخذا من قياس البطاقة، فالعمل واحد فيهما (كتابتان، وزيادة عمر). و`sort` لـ`Slots` قيس بإعادة بناء جدولها بعده، وهو ما ليس في المكتبة اليوم.
- الفروق بين المرات حتى 40% في المليون، فما دونها لا يُعتمد عليه.
- ولا يُقاس هنا أن المتغير المحلي الذي يشير إليه رابط لا يبقى في المسجّلات: **غير مجرَّب**.

**العمر 64 بتاً لا 32.** عمر من 32 بتاً عاد إلى أوله في 77 ثانية من إنشاء وموت متتاليين (جُرّب بـC)، فيحيا رابط ميت. والبديل بلا كلفة: بطاقة بلغت آخر عمرها لا تُعطى ثانية. وعمر `Slots` ‏64 بتاً.

## 3. copy وtake والنقل

**القاعدة: الرابط يعرف الشيء لا مكانه. فهو حي ما دام الشيء حياً أينما انتقل، والنسخة شيء آخر.**

| | الرابط إلى الأصل |
|---|---|
| `append(b, remove(a, i))`، و`take`، و`return`، و`x = remove(a, i)` | حي، ويصل إليه في مكانه الجديد، ولو متغيراً محلياً |
| آخر الدالة والشيء في متغيرها | `nil` |
| `copy(unit)` | الأصل كما هو، والنسخة لا يشير إليها أحد |
| `copy(shot)` وفيه رابط | النسخة تعرف الهدف نفسه |
| `q[i] = Unit(...)` | `nil`: مات القديم وجاء غيره. و`q[i].x = 3` لا يقتل |
| `copy(folder)` و`parent of` | آباء النسخة في النسخة، فالأب يُؤخذ من الملكية. وأبو جذرها `nil` حتى تُضاف |

اخترت ألا تُعاد الروابط الداخلية إلى داخل النسخة كما في Argentum: تحتاج جدولاً في كل `copy`، وتجعل معنى السطر يتوقف على ما في الشيء. **وثمن ذلك كبير:** `saved = copy(world)` للتراجع أو للحفظ تعطي عالماً طلقاته تطير إلى وحدات العالم الأول. و`Slots` تفعل الصواب بلا جهد، لأن المقبض رقم داخل الحاوية
التي نُسخت معه (جُرّب).

## 4. داخل `if shot.target != nil:`

خياران: منع كل ما قد يقتل الهدف حتى آخر الكتلة، أو السماح به وإنهاء الفحص بعده. **المختار الثاني**: الفحص يبقى حتى أول جملة قد تقتل شيئاً من نوع `Unit`، وبعدها `shot.target` اختياري من جديد، والمجمّع يقول أي سطر أنهاه. وهو ما تفعله ميم اليوم حين يُسنَد إلى حقل بعد فحصه.

**ما ينهيه بالضبط:** `remove` من أي قائمة `Unit` أو ما فيه `Unit`، والكتابة فوق شيء منها، و`free`، ونداء دالة **قد تفعل ذلك هي أو ما تناديه**، ونداء عبر متغير من نوع دالة (لا يُعرف ما تفعل). ولا ينهيه `append` ولا `sort`: ينقلان ولا يقتلان، والعنوان يُقرأ من البطاقة كل مرة.

فيلزم المجمّع أن يعرف لكل دالة أي الأنواع قد تقتل، بنقطة ثابتة على البرنامج كله. وإضافة `remove` في دالة بعيدة تُظهر خطأ في ملف لم يتغير. وهذا جديد على ميم: اليوم تُفحص كل دالة من تواقيع ما تنادي وحدها.

**كم سطراً سليماً يُرفض؟** (عددتها بقراءة `bench/programs`، لا بأداة)

| | المنع حتى آخر الكتلة | إنهاء الفحص |
|---|---|---|
| game | 7: النداءان في `act`، و`world.me:120` و`131` و`165` و`187` و`195` | 0 |
| tree | 20 من 22 نداءً يغيّر الشجرة (والاثنان الباقيان هما الموت نفسه) | 0 |

فالمنع لا يُستعمل: أكثر ما تفعله اللعبة بهدف فحصته أن تضربه، والضرب قد يقتله. والصفر في العمود الثاني لأن القتل آخر ما يُفعل في كل كتلة من البرنامجين، ولا يضمن ذلك غيرهما.

## 5. شيئان من قائمة واحدة، وعلاقته باسم في مكانه

`strike(&a.target, &b.target)`: لا يُعرف أنهما شيئان. والاسمان هنا لا يدلان على قائمة واحدة أصلاً، فالفحص ليس `i == j` بل مقارنة عنوانين وقت التشغيل، وإن تساويا فخطأ تشغيل.

ولا يكفي. في `strike(&world, &shot.target)` الثاني **داخل** الأول، ولا يظهر ذلك في اسم. فالقاعدة الآمنة: لا يُعار هدف رابط بـ`&` مع وسيط `&` آخر يمكن أن يُوصل منه إلى `Unit`. وهذا يمنع أكثر دوال game، فكلها تأخذ `&World`. والمخرج أن يُمرَّر الرابط نفسه، ويُفحص في الدالة من جديد.

**هل تغني إحداهما عن الأخرى؟** نعم، في اتجاه واحد. **الاسم في مكانه يغني عن الرابط، والرابط لا يغني عنه**: ما لا يشير إليه رابط (`&grid[y][x]`، و`&m[key]`) يحتاج الاسم. ومع `Slots` يعطي الاسم ما أراده الرابط، والمالك ظاهر في السطر:

```
loop shot in world.shots:
    unit = &world.units[shot.target] ifnil:
        world.lost += 1
        skip
    unit.health -= 5
```

الأصل `world.units` مكتوب، فالقفل بالأسماء يعمل كما هو، ولا تحليل جديد. فهذه هي الطريق الواحدة: المقبض يُخزَّن، والاسم يُستعمل. (**غير مجرَّب**: الاسم في مكانه نفسه وثيقة.)

## 6. أين يجوز

| | الجواب |
|---|---|
| `dynlist[Unit link]`، وقيمة في `dynmap`، وفي صف وتعداد | نعم: ثمانية بايتات تُنسخ كعدد. والميت يبقى في القائمة حتى يحذفه صاحبها |
| مفتاح في `dynmap` | لا: الميتان متساويان (`nil`) وقد كانا مفتاحين |
| هدف محلي | نعم، وينتهي بآخر دالته. وثمنه أن المتغير يسكن الذاكرة |
| هدف هو قيمة في قاموس | نعم، وكبر القاموس ورصّه يكتبان البطاقات كالقائمة. والمفتاح لا يُشار إليه |
| هدف من `str` أو عدد أو `dynlist` | لا: هيكل وحده، فهو ما له هوية |
| رابط إلى قيمة لا اسم لها، `Shot(Unit("x"))` | خطأ ترجمة، وإلا وُلد ميتاً |
| `link of children` و`&folder.children` | لا يُعار: `append(q, x)` في دالة أخرى لا تعرف أي أب. أو يحمل رأس القائمة بطاقة صاحبها، وهو أصح وثمنه ثمانية بايتات لكل قائمة |

## 7. الخيوط

**يعيقها ولا يمنعها.** الجدول للنوع كله، فخيطان لكل منهما عالمه يكتبان في جدول واحد. والمخارج: جدول لكل خيط، فرابط أُرسل إلى خيط آخر يُقرأ في غير جدوله (يجب أن يُرفض إرساله)، أو قفل عند كل نمو وموت. و[تصميم التزامن](design-concurrency.md) يمنع أن تلمس مهمتان متغيراً تكتب فيه إحداهما، ويفحص ذلك
بالأسماء. والكتابة عبر رابط لا اسم فيها. و`Slots` لا تحتاج شيئاً: جدولها داخلها، فينتقل معها كله.

## 8. الصيغة

**نعم للاثنين.** `link` و`of` سياقيتان: اسمان عاديان اليوم لمتغير وحقل ومعامل، و`target Unit link` خطأ صيغة (`E0025`)، ومثله `link of children` (جُرّبا). فتُضافان بعد التجميد ولا يتغير برنامج يعمل. والنوع الذي يشار إليه يكبر، ولا يُرى ذلك إلا في `cstruct`، فلا يُشار إليه.

ويبقى موضعان تحتاجان قراراً فيهما: كيف يُصنع الرابط (`Shot(world.units[1], 0)` تبدو نسخة، والمعنى رابط)، وكيف يُسأل «أهو هو؟» (`==` في ميم للمحتوى، فزران بالاسم نفسه متساويان، ويلزم `is` أو مثلها).

## 9. «عند الضغط على الزر افعل كذا»

**الأبسط بميم اليوم: الفعل قيمة لا دالة.** الزر يحمل عضو تعداد، ودالة واحدة فيها `match` تنفّذه. وهو ما تفعله [Elm](https://thoughtbot.com/blog/msg-passing). البرنامج الثالث أدناه يعمل هكذا على 0.25.

- ما يحتاجه الفعل يُكتب في حمولته، `say(text str)`، ولا يُمسك خفية كما في الإغلاق. فيُطبع ويُحفظ ويُعاد.
- `match` بلا `case _` ترفض أن يُنسى زر.
- كل التغيير في دالة واحدة تأخذ `&Window`.

**ما ينقص اللغة:** لهذا الشكل لا شيء. وينقصها لمن يكتب **مكتبة** واجهات لا تعرف أفعال غيرها، وهي شيء واحد: `func(&App)` ليست نوعاً (`E0574`)، ودالة لها معامل `&` لا تُؤخذ قيمة (`E0706`). فلا يستطيع زر في مكتبة أن يحمل دالة تغيّر التطبيق. والبديل نوع معمَّم، `Button[Action]`، والمكتبة ترجع `Action` ولا تنفّذه.
وإضافة `func(&App)` بعد التجميد لا تكسر شيئاً، فالصيغتان خطأ اليوم.

## 10. البرامج الثلاثة بالشكلين

كل برنامج بميم 0.25 شُغّل وناتجه تحته. والمتخيَّل لم يُترجم.

### لعبة فيها طلقات

**بالروابط** (متخيَّل، 51 سطراً):

```
struct Unit:
    name str
    x i64
    health i64

struct Shot:
    target Unit link
    x i64

struct World:
    units dynlist[Unit] = dynlist[Unit]()
    shots dynlist[Shot] = dynlist[Shot]()
    lost i64 = 0

func toward(x, goal i64) i64:
    if goal > x:
        return x + 1
    if goal < x:
        return x - 1
    return x

func move_shots(world &World):
    flying = dynlist[Shot]()
    loop shot in world.shots:
        if shot.target == nil:
            world.lost += 1
            skip
        x = toward(shot.x, shot.target.x)
        if x != shot.target.x:
            append(flying, Shot(shot.target, x))
            skip
        shot.target.health -= 5
        if shot.target.health <= 0:
            print(shot.target.name, "falls")
            remove(world.units, shot.target)
    world.shots = flying

func main():
    world = World()
    append(world.units, Unit("Ann", 2, 10))
    append(world.units, Unit("wolf", 3, 5))
    loop x in [0, 1]:
        append(world.shots, Shot(world.units[1], x))
    append(world.shots, Shot(world.units[0], 0))
    loop len(world.shots) > 0:
        move_shots(&world)
        if len(world.units) == 1:
            append(world.units, Unit("Bilal", 9, 5))
    print("lost", world.lost)
    loop unit in world.units:
        print(unit)
```

**بميم 0.25** (56 سطراً):

```meem
import collections

struct Unit:
    name str
    x i64
    health i64

struct Shot:
    target collections.Handle[Unit]
    x i64

struct World:
    units collections.Slots[Unit] = collections.Slots[Unit]()
    shots dynlist[Shot] = dynlist[Shot]()
    lost i64 = 0

func toward(x, goal i64) i64:
    if goal > x:
        return x + 1
    if goal < x:
        return x - 1
    return x

func move_shots(world &World):
    flying = dynlist[Shot]()
    loop shot in world.shots:
        place = collections.slot_find(world.units, shot.target)
        if place == nil:
            world.lost += 1
            skip
        goal = world.units.items[place].x
        x = toward(shot.x, goal)
        if x != goal:
            append(flying, Shot(shot.target, x))
            skip
        world.units.items[place].health -= 5
        if world.units.items[place].health <= 0:
            fallen = collections.slot_take(&world.units, shot.target)
            if fallen != nil:
                print(fallen.name, "falls")
    world.shots = flying

func main():
    world = World()
    ann = collections.slot_add(&world.units, Unit("Ann", 2, 10))
    wolf = collections.slot_add(&world.units, Unit("wolf", 3, 5))
    loop x in [0, 1]:
        append(world.shots, Shot(wolf, x))
    append(world.shots, Shot(ann, 0))
    loop len(world.shots) > 0:
        move_shots(&world)
        if collections.slot_len(world.units) == 1:
            _ = collections.slot_add(&world.units, Unit("Bilal", 9, 5))
    print("lost", world.lost)
    loop unit in world.units.items:
        print(unit)
```

```output
wolf falls
lost 1
Unit { name: Ann, x: 2, health: 5 }
Unit { name: Bilal, x: 9, health: 5 }
```

الفرق سطران في كل دورة: `place = ...` واسم طويل بعدها. ومعهما في الأول سؤال لا جواب له في الصفحة: من غيّر `world.units` في `shot.target.health -= 5`؟

### شجرة مجلدات تُنقل فروعها

**بالروابط** (متخيَّل، 30 سطراً):

```
struct Folder:
    name str
    parent Folder link of children
    children dynlist[Folder] = dynlist[Folder]()

func move(folder, into Folder link):
    if folder == nil or into == nil or folder.parent == nil:
        return
    taken = remove(folder.parent.children, folder)
    append(into.children, taken)            // 'parent' changes by itself

func path(folder Folder) str:
    if folder.parent == nil:
        return folder.name
    return path(folder.parent) + "/" + folder.name

func main():
    root = Folder("root")
    append(root.children, Folder("docs"))
    append(root.children, Folder("old"))
    append(root.children[0].children, Folder("notes"))
    docs Folder link = root.children[0]
    if docs == nil:
        return
    notes Folder link = docs.children[0]
    if notes != nil:
        print(path(notes))
    move(docs, root.children[1])
    if notes != nil:
        print(path(notes))
```

هذا أجمل ما في الفكرة: الشجرة تُملك كما تُقرأ، والأب يأتي وحده. و`move(docs, notes)` تكسره (القسم 11، 6).

**بميم 0.25 و`Slots` وحدها** (56 سطراً):

```meem
import collections

struct Folder:
    name str
    parent collections.Handle[Folder]? = nil
    children dynlist[collections.Handle[Folder]] = dynlist[collections.Handle[Folder]]()

func add(tree &collections.Slots[Folder], parent collections.Handle[Folder], name str) collections.Handle[Folder]:
    made = collections.slot_add(&tree, Folder(name))
    hang(&tree, made, parent)
    return made

func hang(tree &collections.Slots[Folder], folder, parent collections.Handle[Folder]):
    above = collections.slot_find(tree, parent)
    place = collections.slot_find(tree, folder)
    if above != nil and place != nil:
        append(tree.items[above].children, folder)
        tree.items[place].parent = parent

func move(tree &collections.Slots[Folder], folder, parent collections.Handle[Folder]):
    place = collections.slot_find(tree, folder)
    if place == nil:
        return
    old = tree.items[place].parent
    if old != nil:
        above = collections.slot_find(tree, old)
        if above != nil:
            at = find_child(tree.items[above].children, folder)
            if at != nil:
                remove(tree.items[above].children, at)
    hang(&tree, folder, parent)

func find_child(children list[collections.Handle[Folder]], folder collections.Handle[Folder]) i64?:
    loop i, child in children:
        if child == folder:
            return i
    return nil

func path(tree collections.Slots[Folder], folder collections.Handle[Folder]) str:
    place = collections.slot_find(tree, folder)
    if place == nil:
        return "(gone)"
    parent = tree.items[place].parent
    if parent == nil:
        return tree.items[place].name
    return path(tree, parent) + "/" + tree.items[place].name

func main():
    tree = collections.Slots[Folder]()
    root = collections.slot_add(&tree, Folder("root"))
    docs = add(&tree, root, "docs")
    old = add(&tree, root, "old")
    notes = add(&tree, docs, "notes")
    print(path(tree, notes))
    move(&tree, docs, old)
    print(path(tree, notes))
```

```output
root/docs/notes
root/old/docs/notes
```

**بميم 0.25 ومكتبة شجرة** (19 سطراً). المكتبة 56 سطراً كتبتها للتجربة خارج المستودع، بلا حذف. والبرنامج يعمل:

```
import trees

func path(tree trees.Tree[str], folder trees.Id) str:
    parent = trees.parent_of(tree, folder)
    if parent == nil:
        return tree.nodes[folder.number].value
    return path(tree, parent) + "/" + tree.nodes[folder.number].value

func main() error?:
    tree = trees.Tree[str]()
    root = trees.add_root(&tree, "root")
    docs = try trees.add(&tree, root, "docs")
    old = try trees.add(&tree, root, "old")
    notes = try trees.add(&tree, docs, "notes")
    print(path(tree, notes))
    try trees.move(&tree, docs, old)
    print(path(tree, notes))
    trees.move(&tree, old, notes) iferr:
        print("refused:", err)
```

ناتجه: `root/docs/notes`، ثم `root/old/docs/notes`، ثم `refused: IntoItself`.

### نافذة فيها أزرار وقائمة وزر محدد

**بالروابط** (متخيَّل، 50 سطراً):

```
enum Action:
    add
    remove_selected
    say(text str)

struct Button:
    label str
    action Action

struct Window:
    buttons dynlist[Button] = dynlist[Button]()
    selected Button link
    lines dynlist[str] = dynlist[str]()                 // the list in the window

func click(window &Window, button Button link):
    if button == nil:
        return
    window.selected = button
    action = copy(button.action)
    do(&window, action)

func do(window &Window, action Action):
    match action:
        case Action.add:
            append(window.lines, "line " + str(len(window.lines) + 1))
        case Action.say(text):
            append(window.lines, text)
        case Action.remove_selected:
            if window.selected != nil:
                remove(window.buttons, window.selected)

func draw(window Window):
    loop button in window.buttons:
        mark = " "
        if button is window.selected:                   // the same one, and not one that is equal
            mark = ">"
        print(mark + "[" + button.label + "]")
    print(window.lines)

func main():
    window = Window()
    append(window.buttons, Button("More", Action.add))
    append(window.buttons, Button("Hello", Action.say("hello")))
    append(window.buttons, Button("Close", Action.remove_selected))
    more Button link = window.buttons[0]
    hello Button link = window.buttons[1]
    close Button link = window.buttons[2]
    loop button in [more, hello, hello, close, close]:
        click(&window, button)
        draw(window)
```

**بميم 0.25** (51 سطراً):

```meem
import collections

enum Action:
    add
    remove_selected
    say(text str)

struct Button:
    label str
    action Action

struct Window:
    buttons collections.Slots[Button] = collections.Slots[Button]()
    selected collections.Handle[Button]? = nil
    lines dynlist[str] = dynlist[str]()                 // the list in the window

func click(window &Window, button collections.Handle[Button]):
    place = collections.slot_find(window.buttons, button)
    if place == nil:
        return
    window.selected = button
    action = copy(window.buttons.items[place].action)
    do(&window, action)

func do(window &Window, action Action):
    match action:
        case Action.add:
            append(window.lines, "line " + str(len(window.lines) + 1))
        case Action.say(text):
            append(window.lines, text)
        case Action.remove_selected:
            button = window.selected
            if button != nil:
                _ = collections.slot_take(&window.buttons, button)

func draw(window Window):
    loop i, button in window.buttons.items:
        mark = " "
        if window.selected != nil and window.selected == collections.slot_handle(window.buttons, i):
            mark = ">"
        print(mark + "[" + button.label + "]")
    print(window.lines)

func main():
    window = Window()
    more = collections.slot_add(&window.buttons, Button("More", Action.add))
    hello = collections.slot_add(&window.buttons, Button("Hello", Action.say("hello")))
    close = collections.slot_add(&window.buttons, Button("Close", Action.remove_selected))
    loop button in [more, hello, hello, close, close]:
        click(&window, button)
        draw(window)
```

```output
>[More]
 [Hello]
 [Close]
[line 1]
 [More]
>[Hello]
 [Close]
[line 1, hello]
 [More]
>[Hello]
 [Close]
[line 1, hello, hello]
 [More]
 [Hello]
[line 1, hello, hello]
 [More]
 [Hello]
[line 1, hello, hello]
```

لا فرق يُذكر: الزر المحدد يُقرأ في موضع واحد. و`draw` أوضح بالروابط.

## 11. عشرة برامج تكسره

«الذاكرة» تعني قراءة ذاكرة حُرّرت إن نُفّذت الفكرة كما وُصفت.

| | البرنامج | ما يحدث | ما يسدّه، وثمنه |
|---|---|---|---|
| 1 | `loop b in world.units[0].brood:` وفيها `append(shot.target.brood, b)`، والهدف هو الوحدة 0 | **الذاكرة**: القائمة تنتقل تحت الحلقة، والقفل بالأسماء لا يراها. (بـ`Slots` يُرفض بـ`E0608`، جُرّب) | قفل بالنوع والحقل: لا كتابة في `brood` عبر أي رابط والحلقة على `brood` ما. ويسري على ما تناديه |
| 2 | `func feed(u &Unit, shot Shot)` تمرّ على `u.brood` وتضيف إلى `shot.target.brood` | **الذاكرة**. ولا شيء عند النداء يقول إن `shot` يغيّر | القفل نفسه عبر الدوال |
| 3 | `hit(&world, &shot.target)`، وفيها `remove(world.units, 0)` | **الذاكرة**: المعامل الثاني يشير إلى ما حُذف | منع إعارة هدف مع `&` يصل إلى نوعه (القسم 5) |
| 4 | `func close(f &Folder)` فيها `f.parent.children = dynlist[Folder]()` ثم `f.name = "x"` | **الذاكرة**: قتلت الدالة معاملها من أبيه | كل كتابة عبر `parent` تُعدّ قتلاً لكل `Folder` مُعار |
| 5 | `score(world.units[0], shot)`، والوحدة فيها مصفوفة كبيرة، والدالة تكتب في `shot.target` | **ناتج خاطئ بصمت**: المعامل يُقرأ بلا نسخ منذ 0.25، فيرى التغيير | النسخ كلما وصل رابط إلى الدالة، فيضيع تحسين 0.25 |
| 6 | `move(docs, notes)` و`notes` داخل `docs` | **تسرّب بلا رسالة**: الفرع يملك نفسه، ولا يصل إليه أحد ولا يُحرَّر. (بـ`Slots` لا تسرّب، لكن `path` تدور حتى يمتلئ المكدس: `E0342`، جُرّب) | مرور على الآباء عند كل `append`: كلفة خفية في كل إضافة |
| 7 | `saved = copy(world)` ثم متابعة اللعب على `saved` | **وضوح**: طلقات النسخة تصيب وحدات الأصل، والروابط حية فلا ينبّه شيء | إعادة الروابط الداخلية، وجدول في كل `copy` |
| 8 | حذف الأموات بالطريقة الشائعة: `kept` فيها `copy(unit)` لكل حي، ثم `world.units = kept` | **وضوح**: كل الروابط تصير `nil`، وتضيع كل الطلقات | لا شيء. يتعلّم المبرمج `remove` بدلها |
| 9 | `if button == window.selected:` وزران بالاسم والفعل نفسيهما | **وضوح**: الاثنان محددان، فـ`==` للمحتوى | كلمة جديدة للهوية |
| 10 | وحدة في `world.units` نُقلت إلى `world.graves` بـ`append(graves, remove(units, i))` | **وضوح**: الرابط حي، فالطلقة تصيب من في القبر. «الموت» في اللعبة ليس موت الذاكرة | لا شيء: هو معنى الرابط. و`Slots` تجيب «ليس هنا» |

**أخطرها الأول**، ومعه 2 إلى 5: شيء واحد بأسباب خمسة. **الرابط اسم ثانٍ قابل للكتابة لشيء له مالك، وأمان ميم كله قائم على ألا يكون هناك اسم ثانٍ.**

**ولو جُعل الرابط للقراءة وحدها؟** يزول 2 و5 حين تكون الكتابة في الدالة نفسها، ويبقى 1 معكوساً (حلقة على `shot.target.brood` وكتابة في `world.units[0].brood`)، و3 و4. ولا تُكتب به اللعبة.

## 12. ثغرتان في `Slots` اليوم

وجدتهما وأنا أقارن. الذاكرة سليمة فيهما، لكنهما تخالفان ما وعد به 0.25، أن المقبض لا يصل إلى غير صاحبه:

1. **`sort_by(units.items, before)`، و`swap`، و`remove` على `items` مباشرة** تحرّك الأشياء ولا يعلم الجدول. مقبض وحدة صحتها 9 أعطى وحدة صحتها 1، بلا رسالة (جُرّب). والوثيقة تقول «أضف وخذ بالدوال»، ولا يمنعه شيء لأن الحقول ظاهرة كلها. **الإصلاح المقترح:** يحمل كل عنصر رقمه، فيُقارن عند `slot_find`، ومعه
   `slot_sort_by` و`slot_swap`. الكلفة قراءة واحدة.
2. **مقبض من حاوية يُسأل عنه في أخرى من النوع نفسه** يعطي شيئاً منها (جُرّب). **الإصلاح المقترح:** أعمار تبدأ من رقم يختلف لكل حاوية، فلا يتفق العمران إلا مصادفة. أو يُكتب في الوثيقة.

ووجدت كذلك أن نوعاً معمَّماً يحمل مقبضاً إلى نفسه (`Handle[Node[T]]?` داخل `Node[T]`) رُفض في دوال معمَّمة برسالة يتساوى فيها النوعان. لم أعزل السبب في مثال صغير.

## لو أراد المالك نموذجاً رغم ذلك

أصغر ما يستحق التجربة: **الجزء الثاني وحده، وللقراءة**. `parent Folder link of children` لا يُكتب عبره، ولا يُعار، ويُقرأ في دالة لا معامل `&` فيها يصل إلى `Folder`. يزول معه 1 إلى 5، ويبقى 6. ويُقاس على `bench/programs/tree`. فإن لم يقصر البرنامج عن شكل المكتبة فلا حاجة إليه.
