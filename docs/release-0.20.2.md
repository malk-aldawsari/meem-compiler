# ميم 0.20.2 — حذف `void`

| 0.20.1 | 0.20.2 |
|---|---|
| `func greet(name str) void:` (كانت مقبولة) | `func greet(name str):` |
| `f func(str) void = greet` | `f func(str) = greet` |
| `list[func(i64) void]` | `list[func(i64)]` |
| `func pick() func(i64) void:` | `func pick() func(i64):` |

- **يكسر**: `void` في أي موضع نوع خطأ ترجمة (`E0587`): «remove 'void': a function with no return type returns nothing».
- الترحيل آلي: `python scripts/migrate_0_20.py --only=void <ملف أو مجلد>` يحذفها من التواقيع وأنواع الدوال، ودليله
  [handbook/migration/0.19-to-0.20.md](handbook/migration/0.19-to-0.20.md).
- نصوص الرسائل التي كانت تذكر `void` تغيّرت بمعرّفاتها نفسها (`E0121` و`E0122` و`E0173` و`E0211` و`E0240`).
- عقد الأدوات يبقى 3: `void` خرجت من `--list-types`، و`returns` في `--list-module` تبقى `"void"` لدالة لا ترجع شيئاً.
  والميزة الجديدة في `features`: `no-void`.
