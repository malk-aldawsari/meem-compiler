# تجربة الذاكرة الثانية

أدوات [../../design-memory-2.md](../../design-memory-2.md). نموذج أولي لا مجمّع: لا يغيّر ملفاً من ملفات المجمّع. من مجلد `lang`:

```sh
P=.env/bin/python; X=my_compiler/docs/experiments/memory-2
$P $X/checker.py program.me          # ما ترفضه كل قاعدة: A (grow)، وB (مالك واحد)، وAB (المشترك)
$P $X/survey.py                      # الذخيرة كلها -> results/survey.json (يلزم لما بعده)
$P $X/convert.py; $P $X/danger.py    # المحوّلات، والخرج قبلها وبعدها
$P $X/owned.py run program.me --debug-mem     # التحرير التلقائي؛ OWNED_RC=1 يشارك النص بعدّاد
$P $X/verify_owned.py [seeds]        # كل ما تقبله B: المجمّع مقابل النموذج
$P $X/unsafe.py; $P $X/auto.py       # البرامج غير الآمنة (يلزم valgrind)، والتي تخدع التحرير التلقائي
$P $X/measure.py [مجلد ملفات 0.6.0]   # bench
```
