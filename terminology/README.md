# Термінологія

Машинний реєстр термінів проєкту та правила найменування.

| Файл | Призначення |
|---|---|
| [`terms.yaml`](terms.yaml) | Канонічний реєстр: ID, uk/en, визначення, аліаси, enum-и |
| [`terms.schema.json`](terms.schema.json) | JSON Schema для валідації реєстру |
| [`naming-rules.md`](naming-rules.md) | Правила найменування файлів, процесів, полів і enum-ів |

Похідний людський довідник — [`docs/14-terminology.md`](../docs/14-terminology.md).

## Швидкі правила

- `id` — незмінний ASCII-ключ; перекладаються лише `uk`/`en`.
- Зовнішні ID контурів — `kebab-case` (`gpv-today`), код — `snake_case` (`run_gpv_today`).
- Enum-значення в даних — англійські `snake_case` і ніколи не перекладаються.
- Один концепт — один ID; синоніми живуть в `aliases_*`.
- Застаріле — `status: deprecated` + `replaced_by`, а не видалення.

## Валідація

```bash
uv run python tools/term_lint.py
uv run python tools/term_render.py --check
```
