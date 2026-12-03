# JSON Schema — нормативні контракти

Усі схеми — **JSON Schema Draft 2020-12**. Вони нормативні: у разі розбіжності між
описом у `docs/` і схемою пріоритет має **схема**.

| Файл | Що описує | Дані |
|---|---|---|
| [`address-slice.schema.json`](address-slice.schema.json) | Адресний зріз (аварійні/планові) | `data/emergency/*`, `data/planned/*` |
| [`gpv-slice.schema.json`](gpv-slice.schema.json) | ГПВ-зріз: 12 підчерг × 48 капсул | `data/gpv/*` |
| [`status.schema.json`](status.schema.json) | Статус контуру | `data/status/*.json` |
| [`unrecognized-addresses.schema.json`](unrecognized-addresses.schema.json) | Сигнальний файл нових/спірних адрес | `data/status/unrecognized-addresses.json` |
| [`manifest.schema.json`](manifest.schema.json) | Маніфест наборів із хешами | `data/manifest.json` |
| [`stats-daily.schema.json`](stats-daily.schema.json) | Добова аналітика відключень і ГПВ | `data/stats/daily.json`, `data/archive/stats/YYYY-MM-DD.json` |
| [`stats-weekly.schema.json`](stats-weekly.schema.json) | Тижнева аналітика відключень і ГПВ | `data/stats/weekly.json`, `data/archive/stats/weekly/YYYY-Www.json` |
| [`community-profile.schema.json`](community-profile.schema.json) | Профіль громади | `data/reference/community-profile.json` |
| [`address-rules.schema.json`](address-rules.schema.json) | Редакторські правила адрес | `data/reference/address-rules.json` |
| [`exclusions.schema.json`](exclusions.schema.json) | Чорний список | `data/reference/exclusions.json` |

> **Заплановано (`docs/17`, Етапи 3–5, статус `proposed`):** `subqueue-{tree,registry,changes,state,review,excluded}.schema.json` — 6 нових схем. До їх створення вони не є нормативними; див. [`docs/07`](../docs/07-data-contracts.md) §13.

## Валідація

```bash
uv run python tools/validate_schemas.py
```

Скрипт перевіряє всі 10 активних схем Draft 2020-12, `terminology/terms.yaml`, приклади в [`docs/07`](../docs/07-data-contracts.md) та [`docs/03`](../docs/03-community-profile.md), `config.yaml` і довідники `data/reference/*.json`.

## Правила зміни

1. Зміна схеми = зміна контракту → оновити `docs/07` і [`CHANGELOG.md`](../CHANGELOG.md).
2. Несумісна зміна → підвищити `MAJOR` у `schema_version`.
3. Сумісне доповнення → `MINOR`; споживачі мають ігнорувати невідомі поля.
