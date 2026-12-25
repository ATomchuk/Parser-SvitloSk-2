# 10. Посібник споживача даних

> Актуально · Оновлено: 2026-12-25 · Джерело істини: цей документ для інтеграції (SvitloSk) · Скоуп пошуку й дисплея: `ADR-009`, `ADR-010`

Цей документ — для розробників застосунку SvitloSk та інших сервісів, що читають дані проєкту.

---

## 1. Що доступно

Живі JSON-файли публікуються в гілці **`data`** і на **GitHub Pages**:
- **GitHub Pages (рекомендовано):** `https://atomchuk.github.io/Parser-SvitloSk-2/data/` (напр. `https://atomchuk.github.io/Parser-SvitloSk-2/data/manifest.json`)
- **GitHub Raw (гілка `data`):** `https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/data/`

| Набір | Файли | Призначення |
|---|---|---|
| Аварійні | `data/emergency/today.json`, `tomorrow.json` | Адреси аварій громади |
| Планові | `data/planned/today.json`, `tomorrow.json`, `upcoming.json` | Адреси планових робіт |
| ГПВ | `data/gpv/today.json`, `tomorrow.json` | 12 підчерг × 48 капсул |
| Канал дисплея | `data/display/today.json`, `tomorrow.json`, `summary.json` | Легкі структуровані зрізи для табло SvitloSk (ADR-010) |
| Маніфест | `data/manifest.json` | Хеші, `generated_at`, `data_contract` (`1.4`), версії |
| Статуси | `data/status/*.json` | Свіжість і стан контурів |
| Довідник підчерг | `data/subqueues/tree.json`, `registry.json`, `changes.json` | Житлова адреса → підчерги ГПВ |
| Аналітика | `data/stats/daily.json`, `weekly.json`, `monthly.json`, `ops-weekly.json` | Добові/тижневі/місячні зведення та операційна статистика ([docs/21](21-stats-specification.md)) |

---

## 2. Як виявляти зміни

1. Читати `data/manifest.json` (легкий).
2. Порівнювати `datasets.<name>.sha256` / `generated_at`.
3. Завантажувати лише ті файли, чий хеш змінився.

> Не покладайтеся на `Last-Modified`/CDN-кеш як на єдине джерело істини.

---

## 3. Кешування та поллінг

- GitHub Raw/CDN може кешувати відповіді (до кількох хвилин).
- Рекомендовано: поллінг `manifest.json` кожні 5–15 хв + cache-busting (`?v=<sha256>`).
- Для «свіжості» орієнтуйтеся на `status/*.json` (`last_success_at`).

---

## 4. Читання адресних даних

- Поділ: `dataset` (`emergency`/`planned`) + `slice` (`today`/`tomorrow`/`upcoming`).
- `event.state`: `upcoming/active/completed/restored/canceled`.
- `is_overdue` (лише `active`) — «триває понад прогноз, але ще на табло».
- `date` — доба; для `upcoming` — `null` і `horizon`.
- Адреси: `addresses[].street`, `houses[]`, `address_status`.
  `unverified_street` показуйте з обережністю (це може бути нова вулиця).

Рекомендоване відображення:
1. «Зараз» — `state=active`.
2. «Далі сьогодні» — `state=upcoming`.
3. «Завершені сьогодні» — `completed/restored/canceled`.
4. «Завтра» — `tomorrow`.
5. «Далі» — `upcoming`.

---

## 5. Читання ГПВ

- `subqueues["1.1"].grid_48` — 48 символів: `1` світло, `0` відключення.
- Для UI: індекс `k` відповідає інтервалу `[k*30хв, (k+1)*30хв)`.
- `intervals` — зручно для текстового подання.
- `status`: `waiting` — графік ще не опубліковано; `expired` — прострочений.
- `revisions_summary` — історія редакцій; `changed_subqueues` — що змінилося останнім.

---

## 6. Сумісність формату даних

- `schema_version` у кожному файлі — технічна позначка структури JSON (не версія самого парсера).
- У маніфесті публікується `data_contract: {major, minor}` (поточна версія — `1.4`).
- Несумісна зміна схеми (`MAJOR`) потребує адаптації споживача.
- Сумісне доповнення (`MINOR`) дозволяє споживачу просто ігнорувати нові незнайомі поля.
- Маніфест містить актуальний `schema_version` для кожного набору.

---

## 7. Обробка помилок і порожніх станів

- `status=error/stale` → показуйте останні валідні дані + позначку «дані можуть бути застарілі».
- Порожній `events: []` при `status=ok` → відключень немає.
- `gpv.status=waiting` → «графік на завтра ще не опубліковано».

---

## 8. Обмеження

- Проєкт **надає окремий ізольований довідник** «адреса → підчерга» (`subqueues`); у зрізах `emergency`/`planned`/`gpv` адресного мапінгу немає.
- Домислювання підчерг заборонено: відсутня адреса — це `not_found`, а не «схоже на» чи вгадування за близькістю.
- Первинне джерело — обленерго; дані надаються «як є», без гарантій.
- Будь ласка, поважайте ліміти: не робіть агресивний поллінг.

---

## 9. Пошук підчерги за адресою (контракт споживача)

> Статус: **діючий контракт v1 (production)**. Джерела: `data/subqueues/*`, `data/reference/*`, `data/status/subqueues-sync.json`. Власного UI/API проєкт у v1 не надає (`docs/01` §5.2).

1. **Вхід:** `(населений пункт, вулиця, номер будинку)`. Якщо н.п. не вказано — не вгадувати; запропонувати вибір (для м. Старокостянтинів — явний вибір, не автоматично).
2. **Нормалізація запиту:** Unicode NFC, уніфікація апострофів/тире, `ё→е`, типи вулиць (`вул.`/`вулиця`, `пров.`, `просп.`, `пл.`, `б-р`, `алея`, `урочище`), регістр і пробіли — за [docs/04](04-address-editorial-rules.md).
3. **Старі назви:** застосувати `data/reference/address-rules.json` (`rename`) або поле `aliases` у `tree.json`/`registry.json`; інакше пошук за `вул. Чапаева` не знайде `вул. Ринкова`.
4. **Села-тезки (4):** `с. Залісся`, `с. Писарівка`, `с. Решнівка`, `с. Дубина` — вимагати явний н.п.; сумнівні вулиці з `data/status/subqueues-review.json` не показувати наосліп.
5. **Будинкові токени:** `28`, `28/1`, `28 кв.2`, `2 блок 4`, `5/6 під.1` — нормалізація за `docs/04`; `house_key` довідника та `houses[]` адресних зрізів уніфікуються через єдиний модуль `src/core/houses.py`.
6. **Результат — завжди масив підчерг:** частина багатоквартирних будинків має 2–3 підчерги (точна кількість — у `subqueues/state.json`); показувати всі, не обирати одну.
7. **`not_found`:** чітке «не знайдено» без fuzzy-матчингу; скеровувати до обленерго.
8. **Свіжість:** показувати `reference_version` XLSX і `age_days` зі статусу; не подавати довідник як онлайн-графік.
9. **Дисклеймер:** первинність офіційного джерела; дані «як є».

### 9.1. Приклади (ілюстративні)

| Запит | Очікуваний результат |
|---|---|
| `м. Старокостянтинів, вул. Авіаторів, 28` | `["2.1", "2.2", "4.1"]` (мультипідчерга) |
| `с. Красносілка, вул. Красносільська, 1` | `["3.1"]` (після фіксу Етапу 0.4) |
| `м. Старокостянтинів, вул. Чапаева, 10` | alias → `вул. Ринкова`, далі звичайний пошук |
| `с. Залісся, вул. Центральна, 5` | `ambiguous` / `review` — не показувати наосліп (село-тезка) |
| `с. Невідоме, вул. Невідома, 1` | `not_found` (без fuzzy-матчингу) |

Приклад результату (JSON-фрагмент для документації, не контракт файла):

```

---

## 10. Читання аналітики (`data/stats/daily.json`, `data/stats/weekly.json`)

Детальна методика розрахунку — у [docs/21-stats-specification.md](21-stats-specification.md), контракти — у [`schemas/stats-daily.schema.json`](../schemas/stats-daily.schema.json) і [`schemas/stats-weekly.schema.json`](../schemas/stats-weekly.schema.json).

1. **Перевіряйте `data_available` і `coverage`:**
   - `data_available: false` означає «дані відсутні», а не `0` відключень.
   - `coverage = "partial"` (замість `"complete"`) сигналізує, що в ту добу/тиждень були збої джерела за телеметрією (`telemetry_issues_count > 0`), неповний тиждень (`< 7` діб) або скасований ГПВ.
   - Для `planned` штатне значення — `"state_at_rollover"` (зріз на момент ротації `00:03`).
2. **Не додавайте `emergency + planned + gpv` вручну:** користуйтеся опційною секцією `combined`, яка вже об'єднала інтервали `GPV ∪ emergency ∪ planned` без подвійного підрахунку; різниця показана у `combined.overlap_house_hours`.
3. **Ураховуйте `unmatched_event_houses`:** частка `combined.affected_addresses_pct` рахується відносно `total_registry_houses`, а реальні житлові адреси з подій, яких немає в XLSX-довіднику `subqueues`, винесені окремо в `unmatched_event_houses`.
4. **Старостинські округи:** для мапи громади або рейтингів використовуйте `combined.by_okruh` (23 одиниці: `city_center` + 22 старостинські округи).

---

## 11. Канал для табло дисплея (`data/display/`)

Похідний zero-HTTP канал (`ADR-010`, контракти [`display-outages.schema.json`](../schemas/display-outages.schema.json) і [`display-summary.schema.json`](../schemas/display-summary.schema.json)), який оновлюється автоматично перед `refresh_manifest()` у тому самому коміті, що й первинні дані. Файли містять лише структуровані факти без готового UI-форматування:

- **`data/display/today.json`** — аварійні й планові події сьогодні, згруповані за структурою громади (адмінцентр `м. Старокостянтинів` → старостинські округи за порядком профілю, порожні округи опущені). Усередині н.п. події відсортовані: `active → upcoming → restored → completed → canceled`, `emergency → planned`, далі за `starts_at`. Замість номерів будинків кожна подія містить компактний список **`streets: [{name, houses_count}]`** (відсортований за спаданням `houses_count`).
- **`data/display/tomorrow.json`** — та сама структура на `D+1` плюс блок `upcoming_preview` (`events_count`, `next_date`, `horizon_to`) із `planned/upcoming.json`.
- **`data/display/summary.json`** — оперативне зведення:
  - `outages_today`: лічильники сьогодні (`emergency_active`, `planned_active`, `upcoming`, `completed`, `settlements`, `houses`, `has_overdue`, `last_change_at`);
  - `gpv`: компактні `intervals` і `hours_by_subqueue` для 12 підчерг на сьогодні (дозволяє обчислювати поточний стан локально між 30-хвилинними оновленнями) та `status`/`has_outages`/`max_hours` на завтра;
  - `yesterday`: підсумок лише за завершену вчорашню добу `D-1` (`emergency_events`, `planned_events`, `affected_houses`, `affected_pct`, `gpv_avg_hours`, `combined_avg_hours`, `max_outage_hours`, `top_settlement`), або `null`, якщо доба не фіналізована;
  - `subqueues`: `reference_version`, `addresses_total`, `last_batch_changes`;
  - `health`: `state` (`ok`/`degraded`), `checked_at`, `stale_contours[]`.json
{
  "settlement_id": "UA68040390010084208",
  "street_id": "st-XXXXXXXX",
  "house": "28",
  "subqueues": ["2.1", "2.2", "4.1"],
  "reference_version": "2026-11-23",
  "age_days": 10,
  "match": "exact"
}
```

---

## 10. Читання аналітики (`data/stats/daily.json`, `data/stats/weekly.json`)

Детальна методика розрахунку — у [docs/21-stats-specification.md](21-stats-specification.md), контракти — у [`schemas/stats-daily.schema.json`](../schemas/stats-daily.schema.json) і [`schemas/stats-weekly.schema.json`](../schemas/stats-weekly.schema.json).

1. **Перевіряйте `data_available` і `coverage`:**
   - `data_available: false` означає «дані відсутні», а не `0` відключень.
   - `coverage = "partial"` (замість `"complete"`) сигналізує, що в ту добу/тиждень були збої джерела за телеметрією (`telemetry_issues_count > 0`), неповний тиждень (`< 7` діб) або скасований ГПВ.
   - Для `planned` штатне значення — `"state_at_rollover"` (зріз на момент ротації `00:03`).
2. **Не додавайте `emergency + planned + gpv` вручну:** користуйтеся опційною секцією `combined`, яка вже об'єднала інтервали `GPV ∪ emergency ∪ planned` без подвійного підрахунку; різниця показана у `combined.overlap_house_hours`.
3. **Ураховуйте `unmatched_event_houses`:** частка `combined.affected_addresses_pct` рахується відносно `total_registry_houses`, а реальні житлові адреси з подій, яких немає в XLSX-довіднику `subqueues`, винесені окремо в `unmatched_event_houses`.
4. **Старостинські округи:** для мапи громади або рейтингів використовуйте `combined.by_okruh` (23 одиниці: `city_center` + 22 старостинські округи).

---

## 11. Канал для табло дисплея (`data/display/`)

Похідний zero-HTTP канал (`ADR-010`, контракти [`display-outages.schema.json`](../schemas/display-outages.schema.json) і [`display-summary.schema.json`](../schemas/display-summary.schema.json)), який оновлюється автоматично перед `refresh_manifest()` у тому самому коміті, що й первинні дані. Файли містять лише структуровані факти без готового UI-форматування:

- **`data/display/today.json`** — аварійні й планові події сьогодні, згруповані за структурою громади (адмінцентр `м. Старокостянтинів` → старостинські округи за порядком профілю, порожні округи опущені). Усередині н.п. події відсортовані: `active → upcoming → restored → completed → canceled`, `emergency → planned`, далі за `starts_at`. Замість номерів будинків кожна подія містить компактний список **`streets: [{name, houses_count}]`** (відсортований за спаданням `houses_count`).
- **`data/display/tomorrow.json`** — та сама структура на `D+1` плюс блок `upcoming_preview` (`events_count`, `next_date`, `horizon_to`) із `planned/upcoming.json`.
- **`data/display/summary.json`** — оперативне зведення:
  - `outages_today`: лічильники сьогодні (`emergency_active`, `planned_active`, `upcoming`, `completed`, `settlements`, `houses`, `has_overdue`, `last_change_at`);
  - `gpv`: компактні `intervals` і `hours_by_subqueue` для 12 підчерг на сьогодні (дозволяє обчислювати поточний стан локально між 30-хвилинними оновленнями) та `status`/`has_outages`/`max_hours` на завтра;
  - `yesterday`: підсумок лише за завершену вчорашню добу `D-1` (`emergency_events`, `planned_events`, `affected_houses`, `affected_pct`, `gpv_avg_hours`, `combined_avg_hours`, `max_outage_hours`, `top_settlement`), або `null`, якщо доба не фіналізована;
  - `subqueues`: `reference_version`, `addresses_total`, `last_batch_changes`;
  - `health`: `state` (`ok`/`degraded`), `checked_at`, `stale_contours[]`.
