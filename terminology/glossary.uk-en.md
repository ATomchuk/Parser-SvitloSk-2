# Glossary uk → en for documentation translation

> Status: **B0 (ADR-010, `docs/19` §6)** · **Not normative.** The machine-readable source of truth is
> [`terminology/terms.yaml`](terms.yaml) (uk+en per term); this file is a translation aid for
> Ukrainian prose. If this glossary and `terms.yaml` disagree, `terms.yaml` wins.

## Rules

1. **Ukrainian is authoritative**; English is an informative derived translation (ADR-010). If the two
   documents disagree, the Ukrainian version prevails.
2. Use the exact `en` value from `terms.yaml` for every registry term; do not invent synonyms.
3. **Never translate:** `term.id`, `enum` ids and values, JSON keys, `schema_version`, statuses,
   contour names, dataset names, file names, paths, dates (ISO 8601) and numeric identifiers.
4. Prefer short sentences, active voice, one term per concept, no idioms. Keep markdown structure and
   heading order identical to the Ukrainian source so anchors stay aligned.
5. Proper Ukrainian names are transliterated in prose (e.g. Старокостянтинів → Starokostiantyniv,
   Хмельницькобленерго → Khmelnytskoblenergo), but **address tokens** keep their original spelling in
   backticks because they are data values (e.g. `вул. Авіаторів`).

## Domain terms

| ID | Ukrainian | English |
|---|---|---|
| `term.gpv` | ГПВ | hourly outage schedule (GPV) |
| `term.subqueue` | підчерга | subqueue |
| `term.capsule` | капсула | capsule |
| `term.grid_48` | сітка 48 капсул | 48-capsule grid |
| `term.interval` | інтервал | interval |
| `term.emergency_outage` | аварійне знеструмлення | emergency outage |
| `term.planned_outage` | планове знеструмлення | planned outage |
| `term.community` | громада | hromada (municipal community) |
| `term.settlement` | населений пункт | settlement |
| `term.starostynskyi_okrug` | старостинський округ | starostynskyi okruh |
| `term.administrative_center` | адміністративний центр | administrative center |
| `term.rem` | РЕМ | regional electric networks (REM) |
| `term.oblenergo` | обленерго | electricity distribution company (oblenergo) |
| `term.primary_source` | першоджерело | primary source |
| `term.slice` | зріз | slice |
| `term.rollover` | естафета доби | daily rollover |
| `term.contour` | контур | contour |
| `term.watchdog` | watchdog | watchdog |
| `term.provenance` | provenance | provenance |
| `term.event` | подія | event |
| `term.address` | адреса | address |
| `term.manifest` | маніфест | manifest |
| `term.daily_snapshot` | зліпок доби | daily snapshot |
| `term.cemented_past` | зацементоване минуле | cemented past |
| `term.horizon` | горизонт | horizon |
| `term.address_subqueue_index` *(proposed)* | довідник «адреса → підчерга» | address-to-subqueue index |

## Data fields

| ID | Ukrainian | English |
|---|---|---|
| `field.schema_version` | версія схеми | schema version |
| `field.event_id` | ідентифікатор події | event ID |
| `field.event_uid` | незмінний ідентифікатор події | immutable event UID |
| `field.street` | вулиця | street |
| `field.full_name` | повна назва | full name |
| `field.houses` | будинки | houses |
| `field.date` | дата | date |
| `field.generated_at` | час генерації | generated at |
| `field.status` | статус | status |
| `field.contour` | контур | contour |
| `field.sha256` | хеш SHA-256 | SHA-256 hash |
| `field.data_available` *(proposed)* | дані доступні | data available |
| `field.coverage` *(proposed)* | покриття | coverage |
| `field.house_key` *(proposed)* | ключ будинку | house key |
| `field.street_match` *(proposed)* | зіставлення вулиці | street match |
| `field.age_days` *(proposed)* | вік даних, днів | data age in days |

## Enum values (never translated in data)

| Enum | Values (uk → en for display) |
|---|---|
| `enum.event.state` | `upcoming` заплановано · `active` триває · `completed` завершено · `restored` відновлено · `canceled` скасовано |
| `enum.slice.status` | `ok` успішно · `waiting` очікується · `stale` застаріло · `canceled` скасовано · `error` помилка |
| `enum.contour.status` | `ok` норма · `degraded` затримка · `attention` увага · `error` помилка |
| `enum.source_state` | `ok` успішно · `empty` порожньо · `blocked` заблоковано · `layout_changed` змінено верстку · `http_error` помилка HTTP |
| `enum.gpv.status` | `waiting` очікується · `initial` початковий · `updated` оновлено · `canceled` скасовано · `expired` прострочено |
| `enum.address_status` | `verified` підтверджено · `unverified_street` непідтверджена вулиця · `ambiguous_range` неоднозначний діапазон · `moved` перенесено |

## Datasets and processes

| ID | English |
|---|---|
| `dataset.emergency` | emergency outages dataset |
| `dataset.planned` | planned outages dataset |
| `dataset.gpv` | GPV dataset |
| `dataset.status` | contour statuses |
| `dataset.manifest` | manifest |
| `dataset.reference` | reference data |
| `dataset.operational` | operational log |
| `dataset.archive` | archive |
| `dataset.subqueues` *(proposed)* | subqueue directory |
| `dataset.stats` *(proposed)* | outage analytics |
| `process.emergency` | emergency contour |
| `process.planned` | planned contour |
| `process.gpv_today` | GPV today contour |
| `process.gpv_tomorrow` | GPV tomorrow contour |
| `process.rollover` | daily rollover |
| `process.watchdog` | watchdog |
| `process.subqueues_sync` *(proposed)* | subqueue directory contour |
| `process.stats` *(proposed)* | analytics contour |

## Do not translate

`id`, `term.*`, `enum.*`, `field.*`, `dataset.*`, `process.*`, `schema_version`, `status` values,
`contour` names (`emergency`, `planned`, `gpv-today`, `gpv-tomorrow`, `rollover`, `subqueues-sync`,
`stats`), dataset names, file names, JSON keys, paths (`data/...`, `docs/...`), dates, SHA-256 hashes,
KATOTTG codes (`UA68040390000011141`), REM id (`12`), and address tokens in backticks.
