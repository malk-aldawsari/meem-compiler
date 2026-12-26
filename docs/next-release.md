# للإصدار القادم

ما تقرر إصلاحه ولم يُنفَّذ بعد. يُحذف البند حين يدخل `CHANGELOG.md`.

## إصلاح `lib.Result[i64].done(5)`

بناء عضو في تعداد معمَّم **مستورد** بمعاملات نوع صريحة خطأ `E0138` («the variable 'Result' is not defined»)، والمستنتج `lib.Result.done(5)` يعمل.

```
import lib

func main():
    r = lib.Result[i64].done(5)      // E0138 اليوم
```

- **السبب:** المحلل النحوي يبني فهرسة على `lib.Result`، ومحمِّل الوحدات يحلّها إلى اسم التعداد **عقدةً** لا نصاً. و`generic_enum_ctor` في `semantic_analyzer.py` يقبل
  النص وحده (`isinstance(obj.var_name, str)`)، فتُقرأ فهرسةَ متغير.
- **يُفحص معه:** الشكل نفسه بأكثر من نوع (`lib.Pair[str, i64].both(...)`)، ولهيكل معمَّم مستورد، ولدالة مستوردة (`lib.fn[i64](...)`).
- **ويُحدَّث:** القيد في [handbook/language/14-generics.md](handbook/language/14-generics.md)، واختبار بجوار `tests/programs/multi/27_qualified_case.me`، و`--symbols` على هذه الصيغة.
