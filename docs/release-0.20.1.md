# ميم 0.20.1 — نوع الإرجاع اختياري

| 0.20.0 | 0.20.1 |
|---|---|
| `func greet(name str) void:` | `func greet(name str):` |
| `extern func release(m raw_pointer) void as "free"` | `extern func release(m raw_pointer) as "free"` |
| `func main() void:` | `func main():` |

- **لا كسر**: `void` صراحةً تبقى مقبولة بالمعنى نفسه. ونوع الدالة يُكتب كاملاً كما كان: `f func(str) void`.
- `return value` في دالة بلا نوع إرجاع خطأ ترجمة (`E0122`)، ورسالته تطلب كتابة النوع.
- الخطأ `E0035` («متوقع نوع الإرجاع») لم يعد يظهر لتوقيع ينتهي بـ`)` ثم `:`.
- **إصلاح**: رسالة `parse` كانت تفتح بـ`«` وتغلق بـ`'`؛ صارت `'five' is not a number`.
- الترحيل: `python scripts/migrate_0_20.py --only=void <ملف أو مجلد>`، ودليله
  [handbook/migration/0.19-to-0.20.md](handbook/migration/0.19-to-0.20.md).
- عقد الأدوات يبقى 3، والميزة الجديدة في `features`: `optional-return-type`.
