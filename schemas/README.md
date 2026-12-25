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
| [`stats-monthly.schema.json`](stats-monthly.schema.json) | Місячна аналітика відключень і ГПВ за календарний місяць | `data/stats/monthly.json`, `data/archive/stats/monthly/YYYY-MM.json` |
| [`stats-ops-weekly.schema.json`](stats-ops-weekly.schema.json) | Щотижнева операційна аналітика кронів і джерел | `data/stats/ops-weekly.json`, `data/archive/stats/ops/YYYY-Www.json` |
| [`subqueue-tree.schema.json`](subqueue-tree.schema.json) | Ієрархічна вітрина «адреса → підчерга» | `data/subqueues/tree.json` |
| [`subqueue-registry.schema.json`](subqueue-registry.schema.json) | Канонічний плоский реєстр адрес і підчерг | `data/subqueues/registry.json` |
| [`subqueue-changes.schema.json`](subqueue-changes.schema.json) | Журнал змін підчерг і адрес | `data/subqueues/changes.json` |
| [`subqueue-state.schema.json`](subqueue-state.schema.json) | Внутрішній стан синхронізації довідника | `data/subqueues/state.json` |
| [`subqueue-review.schema.json`](subqueue-review.schema.json) | Черга аномалій на ручну перевірку | `data/status/subqueues-review.json` |
| [`subqueue-excluded.schema.json`](subqueue-excluded.schema.json) | Журнал автоматично відсіяних об'єктів | `data/status/subqueues-excluded.json` |
| [`community-profile.schema.json`](community-profile.schema.json) | Профіль громади | `data/reference/community-profile.json` |
| [`address-rules.schema.json`](address-rules.schema.json) | Редакторські правила адрес | `data/reference/address-rules.json` |
| [`exclusions.schema.json`](exclusions.schema.json) | Чорний список | `data/reference/exclusions.json` |
| [`display-outages.schema.json`](display-outages.schema.json) | Легка стрічка аварійних і планових відключень для табло SvitloSk | `data/display/today.json`, `data/display/tomorrow.json` |
| [`display-summary.schema.json`](display-summary.schema.json) | Оперативне зведення «Зараз + Вчора» для табло SvitloSk | `data/display/summary.json` |

## Валідація

```bash
uv run python tools/validate_schemas.py
```

Скрипт перевіряє всі 20 активних схем Draft 2020-12, `terminology/terms.yaml`, приклади в [`docs/07`](../docs/07-data-contracts.md) та [`docs/03`](../docs/03-community-profile.md), `config.yaml` і довідники `data/reference/*.json`.

## Правила зміни

1. Зміна схеми = зміна контракту → оновити `docs/07` і [`CHANGELOG.md`](../CHANGELOG.md).
2. Несумісна зміна → підвищити `MAJOR` у `schema_version`.
3. Сумісне доповнення → `MINOR`; споживачі мають ігнорувати невідомі поля.
