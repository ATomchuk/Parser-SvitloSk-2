# Історія змін (Changelog)

Хронологічний журнал змін робочого комплексу **Parser-SvitloSk 2** (без нумерації релізів — фіксуються дати та суть оновлень).

## Масові зміни підчерг `mass_changes`, мініфікація `changes.json` для PWA та `data_contract 1.5` — 2027-01-01

### Додано
- **Схеми та контракт ([`schemas/subqueue-changes.schema.json`](schemas/subqueue-changes.schema.json), [`schemas/display-summary.schema.json`](schemas/display-summary.schema.json), [`src/core/manifest.py`](src/core/manifest.py)):** формалізовано `$defs.massChange` для `summary.mass_changes` у `subqueues/changes.json`, додано опціональне поле `subqueues.mass_changes` у `display/summary.json` (сумісне зі старими зрізами) та підвищено `DATA_CONTRACT_MINOR` до `5` (`data_contract: {major: 1, minor: 5}`).
- **Автоматичне групування масових змін ([`src/core/subqueues/serialize.py`](src/core/subqueues/serialize.py), [`src/core/subqueues/engine.py`](src/core/subqueues/engine.py), [`src/core/retention.py`](src/core/retention.py)):** реалізовано чисті функції `compute_mass_changes()` і `extract_mass_change_totals()` (пороги `≥ 10` адрес або `≥ 50 %` адрес н.п. при `total_addresses ≥ 3` у межах однієї хвилі `reference_version`). У `engine.py` прибрано заглушку `mass_changes=[]`, а `prune_subqueues_history()` тепер перераховує `summary.mass_changes` після видалення старих подій.
- **Канал дисплея й панель моніторингу ([`src/core/display.py`](src/core/display.py), [`src/core/panel.py`](src/core/panel.py)):** `_build_subqueues_summary()` передає валідований `mass_changes` у `data/display/summary.json`; статична панель виводить компактний блок «Масові зміни (30 дн.)» у секції `subqueues`.
- **Локальний інспектор (`local-inspector/inspector/static/app.js`, `local-inspector/inspector/static/styles.css`):** додано банер масових змін `.mass-changes-banner` над таблицею змін `subqueues/changes.json` та розвернуто список змін (найновіші події зверху, до 100 рядків).
- **Сповіщення паблішера про зміни підчерг ([`.github/workflows/subqueues-sync.yml`](.github/workflows/subqueues-sync.yml)):** у кроці `Commit and push data and status changes` додано `id: commit-data` і прапорець `changes_pushed` (чи змінився `data/subqueues/changes.json`), а одразу після нього — `Notify publisher of subqueues change` (`workflow_dispatch` на `Publisher-SvitloSk-2/actions/workflows/subqueue-changes.yml` із `{"ref":"main"}`, `continue-on-error: true`, без зайвого спрацювання на суто статусних комітах).
- **Синхронізація документації (`ADR-010` / `ADR-011`):** розведено колізію нумерації в [`docs/adr/0001-architecture-and-owner-decisions.md`](docs/adr/0001-architecture-and-owner-decisions.md) (`ADR-010` — мовна політика, `ADR-011` — канал дисплея `data/display/`) із синхронним оновленням посилань у `docs/01`, `docs/07`, `docs/10`, `docs/12`, `docs/14`, `docs/README.md`, `terminology/terms.yaml`, `README.md`, `AGENTS.md` та `tests/unit/test_display.py`; актуалізовано [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md) (вихідні інтеграції §4.2, retention 35 дн. / 14 міс., Runbook без `*(план)*`, секрети §10), [`docs/11-security-licensing-ethics.md`](docs/11-security-licensing-ethics.md), [`docs/06-outages-specification.md`](docs/06-outages-specification.md) (динамічний `thead` і фільтрація `ends_at: null`) та [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md) (`FR-14`, `FR-19`, `FR-20`).

### Змінено
- **Мініфікація для PWA на GitHub Pages ([`src/core/panel.py`](src/core/panel.py)):** у `build_pages_site()` до `registry.json` і `tree.json` додано `changes.json` для компактної віддачі через `canonical_json_bytes()` без зміни `canonical_sha256` у `manifest.json`.
- **Документація та термінологія ([`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md), [`docs/10-consumer-guide.md`](docs/10-consumer-guide.md), [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/README.md`](docs/README.md), [`terminology/terms.yaml`](terminology/terms.yaml), [`README.md`](README.md), `local-inspector/README.md`):** додано термін `field.mass_changes` і перегенеровано `docs/14-terminology.md`, узгоджено `data_contract 1.5` у всіх прикладах і шапках, зафіксовано правило агрегації `summary.mass_changes`, пряму доставку для PWA (Варіант A через GitHub Pages) і мініфікацію вітрин у `panel.yml`, а також прибрано дубльований битий фрагмент у `docs/10-consumer-guide.md`.

### Тести
- Додано та оновлено перевірки в [`tests/unit/test_subqueues_engine.py`](tests/unit/test_subqueues_engine.py), [`tests/unit/test_display.py`](tests/unit/test_display.py), [`tests/unit/test_panel.py`](tests/unit/test_panel.py), [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py), [`tests/unit/test_manifest.py`](tests/unit/test_manifest.py) та [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py).

## Мапінг колонок `eventlist` за заголовками та фільтрація `ends_at: null` — 2026-12-30

### Виправлено
- **Парсинг `/shutdown/eventlist` ([`src/core/http.py`](src/core/http.py), [`src/core/eventlist.py`](src/core/eventlist.py)):** додано `EventlistColumnMap`, `DEFAULT_EVENTLIST_COLUMNS` і `resolve_eventlist_columns()` для визначення індексів колонок із `<thead>` (підтримка як старого порядку, так і нового порядку `hoe.com.ua` від `2026-12-30`, де «Вид робіт» перенесено в останню колонку) із fallback лише для фрагментів без `<thead>`. Додано перевірку `_has_eventlist_row_layout_anomaly()`, яка повертає `source_state = "layout_changed"` при невідомих заголовках або зсуві колонок у тілі таблиці, запобігаючи псуванню валідних зрізів вітрини.
- **Фільтрація подій без `ends_at` і термінальних подій ([`src/core/rollover.py`](src/core/rollover.py), [`src/core/eventlist.py`](src/core/eventlist.py)):** виправлено `_event_intersects_window()` та передано `include_open_ended_carryover=False` для `tomorrow` і `upcoming` (та для термінальних/`upcoming` подій без `ends_at`), щоб події з `ends_at: null` не потрапляли в майбутні зрізи (`tomorrow.json`, `upcoming.json`, `display/tomorrow.json`) і не ставали «вічними» після опівнічного rollover. Активні аварії без `ends_at` і надалі переносяться в `today.json` при переході через північ до моменту `restored`/`canceled`.

### Тести
- Додано регресійні юніт-тести у [`tests/unit/test_http.py`](tests/unit/test_http.py), [`tests/unit/test_eventlist.py`](tests/unit/test_eventlist.py) та [`tests/unit/test_rollover.py`](tests/unit/test_rollover.py) на старий/новий порядок колонок, захист `layout_changed` при зсуві та коректну фільтрацію `ends_at: null` у вікнах і під час rollover.

## Інтеграція з модулем клієнтів SvitloSk-2 (`ingest-schedule`) — 2026-12-29

### Додано
- **Скрипт доставки ([`scripts/notify_client_module.py`](scripts/notify_client_module.py)):** компактний CLI-скрипт виключно на стандартній бібліотеці Python 3.12 (без нових залежностей), який формує payload `datasets_updated` для `gpv/today` і `gpv/tomorrow` із `manifest.json` та файлів зрізів (з перевіркою дозволених ключів, відсутності дублікатів, збігу `manifest.date == content.date` і ліміту 1 МБ), підтримує `--dry-run`, тихо пропускає запуск за відсутності `SVITLOSK2_INGEST_URL` або `SVITLOSK2_INGEST_SECRET`, маскує секрет у логах і виконує повтори на мережевих помилках, `429` (з урахуванням `Retry-After` до 90 с) та `5xx` (10 → 30 → 90 с) без повторів на `400`/`401`/`409`/`413`/`422`.
- **Ручний workflow ([`.github/workflows/sync-client-module.yml`](.github/workflows/sync-client-module.yml)):** окремий `workflow_dispatch`-сценарій (без `schedule`) для ручного перенесення актуальних `gpv/today` і `gpv/tomorrow` у модуль клієнтів.
- **Автотести ([`tests/test_notify_client_module.py`](tests/test_notify_client_module.py)):** unit-тести побудови payload, HTTP-контракту, `--dry-run`, валідації входів, пропуску без секретів, політики повторів, редагування секрету в логах і контрактів workflow-файлів.

### Змінено
- **GPV та rollover workflows ([`.github/workflows/gpv-today.yml`](.github/workflows/gpv-today.yml), [`.github/workflows/gpv-tomorrow.yml`](.github/workflows/gpv-tomorrow.yml), [`.github/workflows/daily-rollover.yml`](.github/workflows/daily-rollover.yml)):** після кроку `Notify publisher of data change` додано крок `Notify client module (SvitloSk-2)` із `continue-on-error: true` та умовою реального push у гілку `data` (для `daily-rollover.yml` — додатково `inputs.month == ''`). Інші workflows, `data_contract 1.4`, `pyproject.toml` і `uv.lock` не змінювалися.

## Оптимізації Фази 2: виділення `retention.py` і `subqueues/pipeline.py` — 2026-12-25

### Змінено
- **Модуль retention ([`src/core/retention.py`](src/core/retention.py), [`src/core/rollover.py`](src/core/rollover.py)):** винесено `prune_retention()`, `prune_subqueues_history()` та допоміжні парсери/захист попереднього місяця в окремий чистий модуль; у `rollover.py` залишено реекспорт для повної сумісності.
- **Тонкий раннер `subqueues-sync` ([`src/core/subqueues/pipeline.py`](src/core/subqueues/pipeline.py), [`src/runners/run_subqueues_sync.py`](src/runners/run_subqueues_sync.py)):** оркестрацію `execute_subqueues_sync()` і `SubqueuesSyncOutcome` перенесено в чисте ядро, а `run_subqueues_sync.py` зведено до тонкої CLI-обгортки (~85 рядків) із реекспортом.

## Оптимізації Фази 1: CI-форматування, мініфікація `display/` на Pages і компактний `registry.json` — 2026-12-25

### Змінено
- **Мініфікація `data/display/` у GitHub Pages ([`src/core/panel.py`](src/core/panel.py)):** при збірці `_site/data/display/` файли `today.json`, `tomorrow.json` та `summary.json` записуються компактно через `canonical_json_bytes()` зі збереженням читабельного вигляду в гілці `data`.
- **Компактний запис `subqueues/registry.json` ([`src/core/storage.py`](src/core/storage.py), [`src/core/subqueues/serialize.py`](src/core/subqueues/serialize.py)):** `atomic_write_json()` і `write_json_if_changed()` отримали параметр `indent: int | None = 2` (при `None` — `separators=(",", ":")`); `registry.json` тепер зберігається компактно без зміни `canonical_sha256` у `manifest.json` (`tree.json` і `changes.json` лишаються у `indent=2`).

### Виправлено
- **CI `ruff format` ([`src/core/stats_guard.py`](src/core/stats_guard.py), [`tests/unit/test_stats_guard.py`](tests/unit/test_stats_guard.py)):** приведено форматування до стандарту проєкту (`ruff format --check` знову зелений на всіх файлах).

### Тести
- Додано перевірки мініфікації `_site/data/display/*.json` та незмінності `canonical_sha256` у [`tests/unit/test_panel.py`](tests/unit/test_panel.py) і тест компактного запису/ідемпотентності `write_json_if_changed(..., indent=None)` у [`tests/unit/test_storage_status.py`](tests/unit/test_storage_status.py).

## Похідний канал для табло дисплея `data/display/` та `data_contract 1.4` — 2026-12-25

### Додано
- **Схеми та ADR:** додано `ADR-010` у [`docs/adr/0001-architecture-and-owner-decisions.md`](docs/adr/0001-architecture-and-owner-decisions.md) та 2 нові JSON Schema Draft 2020-12: [`schemas/display-outages.schema.json`](schemas/display-outages.schema.json) (`display/today.json`, `display/tomorrow.json`) і [`schemas/display-summary.schema.json`](schemas/display-summary.schema.json) (`display/summary.json`).
- **Чисте ядро й CLI:** реалізовано [`src/core/display.py`](src/core/display.py) (`build_display_outages()`, `build_display_summary()`, `refresh_display_channel()`) і тонкий раннер [`src/runners/run_display.py`](src/runners/run_display.py). Групування виконується за канонічним порядком громади (адмінцентр → старостинські округи), сортування подій — за станом (`active` → `upcoming` → `restored` → `completed` → `canceled`), типом (`emergency` → `planned`) і `starts_at`; у кожній події замість номерів будинків публікується компактний список `streets: [{name, houses_count}]`, відсортований за `(-houses_count, name)`. У `summary.json` — компактні інтервали ГПВ по 12 підчергах, коротка статистика лише за вчора (`D-1`, включно з `max_outage_hours` і `top_settlement`), версія й зміни `subqueues` та `health`.
- **Інтеграція без нових cron/HTTP:** `refresh_display_channel()` викликається перед `refresh_manifest()` у [`src/core/eventlist.py`](src/core/eventlist.py), [`src/core/gpv/engine.py`](src/core/gpv/engine.py), [`src/core/rollover.py`](src/core/rollover.py) та [`src/core/subqueues/serialize.py`](src/core/subqueues/serialize.py); набори `display/{today,tomorrow,summary}` додано в `SHOWCASE_DATASETS` ([`src/core/storage.py`](src/core/storage.py)) і у віддзеркалення/посилання [`src/core/panel.py`](src/core/panel.py).

### Змінено
- **Версія контракту ([`src/core/manifest.py`](src/core/manifest.py)):** `DATA_CONTRACT_MINOR` підвищено з `3` до `4` (`data_contract: {major: 1, minor: 4}`).

### Документація та тести
- Синхронізовано [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md), [`schemas/README.md`](schemas/README.md), [`terminology/terms.yaml`](terminology/terms.yaml) (`dataset.display`), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/07-data-contracts.md`](docs/07-data-contracts.md) (§1, §8, §9.2, §13), [`tools/validate_schemas.py`](tools/validate_schemas.py) і [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py).
- Додано [`tests/unit/test_display.py`](tests/unit/test_display.py); оновлено очікування `data_contract.minor == 4` у [`tests/unit/test_manifest.py`](tests/unit/test_manifest.py) та [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py).

## Подобова розбивка ГПВ `gpv.days[].hours_by_subqueue` та `data_contract 1.3` — 2026-12-24

### Додано
- **Схеми ([`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json), [`schemas/stats-monthly.schema.json`](schemas/stats-monthly.schema.json)):** додано опціональне nullable-поле `hours_by_subqueue` у `gpvWeeklyDay` і `gpvMonthlyDay` (12 ключів `"1.1"…"6.2"`, `number` у `[0, 24]`, або `null`) для сумісності із замороженими старими архівами.
- **Обчислення ([`src/core/analytics.py`](src/core/analytics.py)):** у `_build_period_gpv_section()` кожен елемент `gpv.days[]` тепер містить `hours_by_subqueue` зі значеннями `f.by_subqueue[sq]["outage_hours"]` для доступних діб або `None` для недоступних.
- **Валідаційний гейт ([`src/core/stats_guard.py`](src/core/stats_guard.py)):** у спільному `_validate_common()` для `weekly`/`monthly` перевіряється точний набір 12 ключів, числові значення (без `bool`) у `[0, 24]`, а коли `hours_by_subqueue` заповнене для всіх доступних діб — збіг суми по днях із `gpv.total_hours_by_subqueue[sq]` (допуск `0.2`).

### Змінено
- **Версія контракту ([`src/core/manifest.py`](src/core/manifest.py)):** `DATA_CONTRACT_MINOR` підвищено з `2` до `3` (`data_contract: {major: 1, minor: 3}`).

### Документація та тести
- Синхронізовано [`terminology/terms.yaml`](terminology/terms.yaml) (`field.hours_by_subqueue`), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/07-data-contracts.md`](docs/07-data-contracts.md) (приклади `manifest`, `stats-weekly`, `stats-monthly`), [`docs/21-stats-specification.md`](docs/21-stats-specification.md) (§5, §6.4, §7.3).
- Додано тести подобової розбивки, збігу сум і зворотної сумісності зі старими архівами у [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py) і [`tests/unit/test_stats_guard.py`](tests/unit/test_stats_guard.py); оновлено очікування `data_contract.minor == 3` у [`tests/unit/test_manifest.py`](tests/unit/test_manifest.py) та [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py).

## Розбивка будинків по підчергах `gpv.houses_by_subqueue` та `data_contract 1.2` — 2026-12-24

### Додано
- **Схеми ([`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json), [`schemas/stats-monthly.schema.json`](schemas/stats-monthly.schema.json)):** додано опціональне nullable-поле `gpv.houses_by_subqueue` (12 ключів `"1.1"…"6.2"`, `integer >= 0`) поруч із `total_hours_by_subqueue` для зворотної сумісності із замороженими архівами; `schema_version` лишається `"1.0"`.
- **Обчислення ([`src/core/analytics.py`](src/core/analytics.py)):** `_build_period_gpv_section()` формує `houses_by_subqueue` із `latest_registry.tuple_counts` (синхронно з `registry_reference_version` і `combined.total_registry_houses`; мультипідчерговий будинок входить у кожну свою підчергу); за відсутності реєстру/даних і в Day-0 плейсхолдері `build_waiting_stats_placeholders()` повертається `None`.
- **Валідаційний гейт ([`src/core/stats_guard.py`](src/core/stats_guard.py)):** у спільному `_validate_common()` для `weekly` та `monthly` перевіряється точний набір 12 ключів, цілочисельність (`_is_int`, без `bool`) і невід'ємність; за наявності `combined.total_registry_houses` — `val <= total_registry_houses` та `sum >= total_registry_houses` (без вимоги рівності `==`).

### Змінено
- **Версія контракту ([`src/core/manifest.py`](src/core/manifest.py)):** `DATA_CONTRACT_MINOR` підвищено з `1` до `2` (`data_contract: {major: 1, minor: 2}`).

### Документація та тести
- Синхронізовано [`terminology/terms.yaml`](terminology/terms.yaml) (`field.houses_by_subqueue`), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/07-data-contracts.md`](docs/07-data-contracts.md) (приклади `manifest`, `stats-weekly`, `stats-monthly`), [`docs/21-stats-specification.md`](docs/21-stats-specification.md) (§5, §6.4, §7.3).
- Додано тести мультипідчергової розбивки й інваріантів у [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py) і [`tests/unit/test_stats_guard.py`](tests/unit/test_stats_guard.py); оновлено очікування `data_contract.minor == 2` у [`tests/unit/test_manifest.py`](tests/unit/test_manifest.py) та [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py).

## Готовність періодів, стабільні редакції архівів і життєвий цикл місячної чернетки — 2026-12-23

### Додано
- **Чистий контракт готовності періоду ([`src/core/stats_readiness.py`](src/core/stats_readiness.py)):** `period_state(kind, payload)` повертає `"ok"` лише за повного календарного періоду (`covered_days == expected_days == calendar_days`, `missing_days == []`, `combined.data_available is True`), інакше `"waiting"`; `period_ready(payload)` додатково вимагає `status == "ok"` і визначає `kind` за `iso_week`/`month`. Обидві функції реекспортовано зі [`src/core/stats_guard.py`](src/core/stats_guard.py); builders [`src/core/analytics.py`](src/core/analytics.py) ставлять `status` через `period_state`.
- **Готовність дайджестів у `status/stats.json.details` ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** точні ключі `weekly_digest` і `monthly_digest` з об'єктами `{period, covered_days, expected_days, ready, frozen, revision}` для очікуваних періодів; за відсутності/пошкодження архіву — очікуваний `period` і `null`-поля, `ready: false`. Вкладений `digest_readiness` прибрано.
- **Ручний бекфіл місяця ([`src/runners/run_daily_rollover.py`](src/runners/run_daily_rollover.py), [`.github/workflows/daily-rollover.yml`](.github/workflows/daily-rollover.yml), `backfill_monthly_stats()` у [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `--month YYYY-MM` перебудовує місячний архів без ротації/retention; старіші місяці — archive-only, останній завершений — також вітрина (якщо місяць готовий) і синхронне оновлення `status/stats.json` (`details.monthly_digest`); відповідь містить `skipped_reason`; додано `workflow_dispatch.inputs.month` (`set -o pipefail`); незавершений/некоректний місяць → код 2, збій gate → код 1; `refresh_manifest()` оновлює SHA.
- **Захист готової тижневої вітрини та ріст неповного тижня ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `stats/weekly.json` не перезаписується неповним тижнем (`status: "waiting"`), якщо вже містить готовий тиждень (`status: "ok"`); `_stats_ready()` виявляє зростання `covered_days` для незаморожених неповних тижнів і відставання вітрини.
- **Конфіг ([`config.yaml`](config.yaml), [`src/core/config.py`](src/core/config.py)):** `retention.monthly_completion_grace_days` (типово 7, ціле >= 0).

### Змінено
- **Валідаційний гейт weekly/monthly ([`src/core/stats_guard.py`](src/core/stats_guard.py)):** календарні межі й `expected_days`, узгодженість `covered_days`/`missing_days`, `status: "ok"` лише за повного покриття й `combined.data_available: true`, 4–6 неперервних `weeks[]` із сумами для місяця, узгодженість `avg_hours_per_house`/`avg_hours_per_affected_house`/`avg_daily_hours_per_affected_house` і `affected_addresses_pct` із сумами (паритет із Publisher gate).
- **Стабільні редакції архівів ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `revision` weekly/monthly стартує з 1 і збільшується лише за семантичної зміни payload (канонічне порівняння ігнорує `generated_at`, `finalized_at`, `revision`); timestamp-only перезбірка не переписує архів і не змінює редакцію; заморожений архів ніколи не переписується. Для weekly вітрина може синхронізуватися із замороженого архіву.
- **Життєвий цикл місяця ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** частковий місяць → чернетка `archive/stats/monthly/YYYY-MM.json` зі `status: "waiting"` і `recompute_frozen: false`; `stats/monthly.json` оновлюється лише для готового повного непошкодженого місяця; `_stats_ready` приймає чернетку без вітрини й перезбирає її, коли зростає кількість сирих діб; на `monthly_completion_deadline` (перше число наступного місяця + grace days) неповний місяць заморожується як `waiting` без вітрини; bootstrap-tail guard — після дедлайну новий неповний місячний архів із нуля не створюється.
- **Retention ([`src/core/rollover.py`](src/core/rollover.py)):** захист сирих архівів, телеметрії та знімків `subqueues` попереднього місяця (разом із базовим знімком `<= 1-го числа`) діє за часом до `monthly_completion_deadline` навіть без чернетки, а також поки наявний архів незаморожений; `prune_retention`/`prune_subqueues_history` отримали `monthly_completion_grace_days`.

### Документація та тести
- Оновлено [`docs/21-stats-specification.md`](docs/21-stats-specification.md) (§6.5 контракт готовності, §6.6 життєвий цикл місяця, §7.3–7.4 статуси/редакції/бекфіл), [`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json), [`schemas/stats-monthly.schema.json`](schemas/stats-monthly.schema.json) (описи `revision`/`status`/`recompute_frozen`, без нових обов'язкових полів), [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md).
- Додано [`tests/unit/test_stats_readiness.py`](tests/unit/test_stats_readiness.py); розширено [`tests/unit/test_stats_guard.py`](tests/unit/test_stats_guard.py) і [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py) (редакції, чернетки/grace, bootstrap-tail, захист retention, статус-об'єкти, `--month`); оновлено очікування старого тесту, де частковий місяць отримував вітрину.

## Місячна аналітика (`stats/monthly.json`), SHA-256 архівів у маніфесті та `data_contract 1.1` — 2026-12-22

### Додано
- **Місячна аналітика ([`src/core/analytics.py`](src/core/analytics.py), [`src/core/stats_guard.py`](src/core/stats_guard.py), [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** реалізовано `build_monthly_stats()`, `validate_monthly_stats()` і `finalize_monthly_stats()` за завершений календарний місяць із календарними тижневими фрагментами `weeks[]`, приведенням до еталонної версії реєстру місяця, чистим `combined.avg_daily_hours_per_affected_house` і негайним заморожуванням (`recompute_frozen: true`).
- **Схема та контракт:** створено [`schemas/stats-monthly.schema.json`](schemas/stats-monthly.schema.json); синхронізовано [`schemas/README.md`](schemas/README.md), [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`docs/21-stats-specification.md`](docs/21-stats-specification.md), [`tools/validate_schemas.py`](tools/validate_schemas.py), [`tools/term_lint.py`](tools/term_lint.py) і [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py).
- **Архіви статистики в маніфесті ([`src/core/storage.py`](src/core/storage.py), [`src/core/manifest.py`](src/core/manifest.py)):** `refresh_manifest()` додає `stats/monthly`, `stats/weekly/<YYYY-WNN>` і `stats/monthly/<YYYY-MM>` із канонічним `sha256` (пропускаючи пошкоджені файли); версію `data_contract` підвищено до `{major: 1, minor: 1}`.
- **Панель ([`src/core/panel.py`](src/core/panel.py)):** додано картку та посилання на `stats/monthly.json` (коли файл наявний).

### Змінено
- **Retention із запасом на 31-денний місяць ([`config.yaml`](config.yaml), [`src/core/config.py`](src/core/config.py), [`src/core/rollover.py`](src/core/rollover.py)):** `archive_days`, `stats_days` і `subqueues_archive_days` збільшено з `30` до `35` діб; додано `stats_monthly_months: 14` (`_parse_iso_month_stem` у `prune_retention`) та захист сирих архівів і телеметрії попереднього календарного місяця до запису `archive/stats/monthly/YYYY-MM.json`.
- **Покриття `gpv.coverage` у `weekly` та `monthly` ([`src/core/analytics.py`](src/core/analytics.py)):** `_build_period_gpv_section()` перевіряє `f.coverage == "complete"` для кожної доби, тому день із відсутньою підчергою ГПВ переводить і тижневе, і місячне `gpv.coverage` (та `combined.coverage`) у `"partial"`.

### Виправлено (за результатами рев'ю `4c84f41` — 2026-12-22)
- **Частковий місяць більше не заморожується завчасно ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `finalize_monthly_stats()` ставить `recompute_frozen: true` лише коли місяць повний (`covered_days == expected_days` без пошкоджених діб) або початок місяця вже старший за `archive_days` (`35` дн.); `_stats_ready()` виявляє появу нових діб у незамороженому місяці й запускає перезбирання.
- **Канонізація `unique_houses_week` / `unique_houses_month` (Варіант А, [`src/core/analytics.py`](src/core/analytics.py)):** `_build_period_address_section()` канонізує зіставлені з реєстром адреси через еталонний реєстр періоду (`aliases`) для `unique_houses_*`, `avg_hours_per_affected_house` і `top_settlements[]`, зберігаючи `unmatched`-адреси поза реєстром.
- **Чесний `weeks[].coverage` у `monthly` ([`src/core/analytics.py`](src/core/analytics.py)):** фрагмент отримує `coverage: "complete"` лише коли в кожній добі наявні всі три контури (`emergency` і `gpv` у стані `complete`, `planned` доступний і не `partial`) без збоїв телеметрії.
- **Стійкість до битого UTF-8 ([`src/core/storage.py`](src/core/storage.py), [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `_scan_stats_archives()`, `_read_archive_safe()` і `load_day_telemetry()` перехоплюють `UnicodeError` разом із `OSError` та `json.JSONDecodeError`.
- **Захист історичних знімків `subqueues` ([`src/core/rollover.py`](src/core/rollover.py)):** `prune_retention()` і `prune_subqueues_history()` захищають сирі архіви, телеметрію та знімки підчерг попереднього місяця (разом із базовим знімком `<= 1-го числа`), поки `archive/stats/monthly/YYYY-MM.json` не заморожено (`_is_monthly_archive_frozen`).
- **Приклад маніфесту ([`docs/07-data-contracts.md`](docs/07-data-contracts.md)):** синхронізовано `data_contract.minor` із `0` на `1`.
- **Без створення «хвостових» часткових місяців ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** `finalize_monthly_stats()` не створює новий неповний місячний архів із нуля, якщо початок місяця вже старший за `archive_days` (`35` дн.), а `_stats_ready()` не вимагає такий архів.

## Аудит модуля статистики: еталонний реєстр тижня, валідаційний гейт і тихі збої — 2026-12-21

### Виправлено
- **Усунення подвійного підрахунку в тижневій статистиці ([`src/core/analytics.py`](src/core/analytics.py)):** замість правила `union` із Хвилі 3 усі адреси тижня (у `combined`, `gpv` та відсотках `emergency`/`planned`) приводяться до **останньої (еталонної) версії реєстру тижня** через прямі ключі та `aliases`. Ключі, відсутні в еталонній версії, відкидаються з лічильників будинків/округів, але їхні години лишаються у `total_house_hours`.
- **Чисельник `affected_addresses_pct` у `emergency`/`planned` ([`src/core/analytics.py`](src/core/analytics.py)):** рахується лише за унікальними зіставленими з реєстром будинками (без незіставлених адрес і технічних виключень `disposition == "excluded"`).
- **Зняття маскувального обрізання ([`src/core/analytics.py`](src/core/analytics.py)):** прибрано `min(100.0, ...)` у `_calc_affected_pct()` і `min(24.0, ...)` у добових середніх годинах, щоб помилки не ховалися за штучним `100.0%` чи `24.0` год.
- **DST-узгодженість у `combined` ([`src/core/analytics.py`](src/core/analytics.py)):** у дні переходу літній/зимовий час будинки лише під ГПВ у `combined` рахуються через реальні інтервальні години (`_intervals_hours`), як і будинки з перетином подій.

### Додано
- **Валідаційний гейт перед записом ([`src/core/stats_guard.py`](src/core/stats_guard.py), [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** чиста перевірка інваріантів (`affected <= total` для громади й кожного округу, суми `by_okruh`, `pct` у `[0, 100]`, `gpv.affected <= combined.total_registry_houses`, межі годин `25`/`175`, невід'ємність лічильників і годин). При порушенні зріз не записується, а `status/stats.json` отримує `status: "error"` із `details.gate_violations`.
- **Діагностика тихих збоїв ([`src/core/analytics.py`](src/core/analytics.py), [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** відсутня або некоректна сітка підчерги ГПВ знижує `gpv.coverage` до `"partial"` із приміткою в `summary_text`; відсутність `community-profile.json` за наявного реєстру підчерг дає `status: "attention"`; ретроактивний вибір реєстру, пошкоджені доби тижня й кількість відкинутих історичних ключів фіксуються в `details`.

### Змінено
- **Пошкоджена доба в новому тижні й кеш прогону ([`src/core/stats_pipeline.py`](src/core/stats_pipeline.py)):** додано per-run кеш `_RunCache` (архіви й телеметрія кожної доби читаються один раз за `_sync_stats_for_date`); якщо тижневий архів іще не існує, пошкоджена доба не блокує побудову часткового тижня (`missing_days` / `partial`, але `status: "error"`).
- **Документація та тести:** оновлено [`docs/21-stats-specification.md`](docs/21-stats-specification.md), [`docs/09-testing-and-quality.md`](docs/09-testing-and-quality.md), [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md); додано [`tests/unit/test_stats_guard.py`](tests/unit/test_stats_guard.py) і нові кейси в `test_analytics.py` та `test_analytics_rollover.py`.

## Хвиля 3 (Блоки 3А + 3Б): `ops-weekly.json` (`ST-11`), `unmatched_by_street` (`ST-9`), розведення `gpv-tomorrow` і мінімізація Pages (`P1-9`) — 2026-12-21

### Додано
- **Операційна аналітика кронів (`ST-11`):** створено схему [`schemas/stats-ops-weekly.schema.json`](schemas/stats-ops-weekly.schema.json), чисте ядро [`src/core/ops_analytics.py`](src/core/ops_analytics.py) (із включенням `maintenance` у `_ERROR_SOURCE_STATES`) та `finalize_ops_weekly_stats()` у [`src/core/stats_pipeline.py`](src/core/stats_pipeline.py); додано `stats/ops-weekly` у [`src/core/storage.py`](src/core/storage.py), retention `archive/stats/ops/` у [`src/core/rollover.py`](src/core/rollover.py) і картку в [`src/core/panel.py`](src/core/panel.py). [`tools/schedule_advisor.py`](tools/schedule_advisor.py) переведено на тонку CLI-обгортку над `src/core/ops_analytics.py`.
- **Незіставлені адреси за вулицями (`ST-9`):** адитивно розширено [`schemas/stats-daily.schema.json`](schemas/stats-daily.schema.json) і [`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json) полем `combined.unmatched_by_street` (топ-25 вулиць, до 10 прикладів будинків).
- **Синхронізація контрактів:** оновлено [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`schemas/README.md`](schemas/README.md), [`tools/validate_schemas.py`](tools/validate_schemas.py) та [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py).

### Змінено
- **Узгодженість тижневого `by_okruh` ([`src/core/analytics.py`](src/core/analytics.py)):** при зміні реєстру `subqueues` посеред тижня знаменники `total_registry_houses` і `by_okruh[].total_houses` обчислюються як `union` усіх активних версій реєстру тижня (`0 <= affected_houses <= total_houses`).
- **Мінімізація Pages-артефакту (`P1-9`, [`src/core/panel.py`](src/core/panel.py)):** `subqueues/registry.json` та `tree.json` у `_site/data/subqueues/` записуються в компактному JSON (`canonical_json_bytes`).
- **Тюнінг розкладу `gpv-tomorrow` ([`config.yaml`](config.yaml), [`.github/workflows/gpv-tomorrow.yml`](.github/workflows/gpv-tomorrow.yml), [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md), [`README.md`](README.md)):** зміщено слоти на `19:38` і `20:08–23:38` кожні 15 хв (`:08/:23/:38/:53`, резервний `cron` `:13/:28/:43/:58`, guard `-lt 19`), щоб усунути 11 колізій із `emergency` (`:02/:32`) та порожню годину `18:xx`.

## Підготовка сумісного версіонування `data_contract` для паблішера та тест нічних подій — 2026-12-19

### Додано
- **[`schemas/manifest.schema.json`](schemas/manifest.schema.json), [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`docs/14-terminology.md`](docs/14-terminology.md):** додано опціональний об'єкт `data_contract` (`{major: int>=1, minor: int>=0}`, `additionalProperties: false`) до схеми маніфесту (без додавання в `required` і без емісії в `src/core/manifest.py` до оновлення знімка схеми на боці `Publisher-SvitloSk-2`).
- **[`tests/unit/test_contracts.py`](tests/unit/test_contracts.py), [`tests/unit/test_rollover.py`](tests/unit/test_rollover.py):** додано перевірку опціонального поля `data_contract` у `manifest.schema.json` та регресійний тест `test_overnight_event_preserved_across_two_days` (збереження повних `starts_at`/`ends_at` і незмінного `event_uid` для нічних подій `emergency`/`planned` у зрізах двох діб).
- **[`src/core/manifest.py`](src/core/manifest.py), [`tests/unit/test_manifest.py`](tests/unit/test_manifest.py):** увімкнено емісію `"data_contract": {"major": 1, "minor": 0}` у `build_manifest()` після оновлення знімка схеми на боці `Publisher-SvitloSk-2`.

## Стійкість подвійного радара ГПВ до редагованих новин і копіпаст-шаблонів — 2026-12-17

### Виправлено
- **[`src/core/gpv/engine.py`](src/core/gpv/engine.py):** додано відстеження `seen_news_titles` (`url → title`) у `details` статусу контуру та повторне завантаження щоденної новини за `target_date` при зміні її заголовка (обленерго оновлює ту саму URL протягом доби) або при виявленні `unparsed`-заглушки на `/page/pogodinni-vidkljuchennja` (із пригніченням `unparsed_notice` заглушки після успішного підхоплення валідного блока з новини за тими ж `(target_date, update_time)`). Ізольовано `title_hint` багатосегментних новин через `allow_title_update_time=(len(news_segments) == 1)`.
- **[`src/core/gpv/grammar.py`](src/core/gpv/grammar.py):** у `parse_gpv_block()` надано пріоритет власному заголовку сегмента перед `title_hint` і усунено хибну класифікацію повного 12-підчергового оновлення зі штампом часу та скопійованою фразою «Додаткові години відсутності електроенергії» як `delta_addition` — тепер такі блоки обробляються як `intraday_override`.
- **Фікстура, тести та документація:** додано реальний знімок [`tests/fixtures/gpv/full_update_with_delta_header_17dec.txt`](tests/fixtures/gpv/full_update_with_delta_header_17dec.txt), unit/integration-тести у [`tests/unit/test_gpv_grammar.py`](tests/unit/test_gpv_grammar.py) і [`tests/integration/test_gpv_pipeline.py`](tests/integration/test_gpv_pipeline.py), а також оновлено [`docs/05-gpv-specification.md`](docs/05-gpv-specification.md) і [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md).

## Реалізація виправлень якості адрес (`AQ-1`, `AQ-3..5`, `AQ-7`) та офлайн-механізму звірки вулиць (`street-verify`) — 2026-12-16

### Додано
- **[`tools/street_verifier/`](tools/street_verifier/__main__.py):** реалізовано офлайн-інструмент звірки вулиць усіх 67 н.п. громади (`sources-map.yaml` із КАТОТТГ-якорями `67/67`, ввічливий кешований HTTP-клієнт `fetcher.py` з детектором WAF/CAPTCHA, `lxml.html`-адаптери `kadastrovakarta` та `postcode_in_ua` з підтримкою `windows-1251` і детектором `layout_changed`/`wrong_settlement_match`, `osm_local`, 3-рівневий `matcher.py` із голосуванням вердиктів і генерацією звітів `report.json`, `report.md`, `proposed-profile.patch.json`, `SOURCES_SNIPPET.md` у `tmp/street_verify/`).
- **[`data/reference/community-profile.json`](data/reference/community-profile.json), [`data/reference/exclusions.json`](data/reference/exclusions.json), [`SOURCES.md`](SOURCES.md) (`AQ-2`):** застосовано повний патч за результатами звірки 67 н.п. — додано `109` вулиць, підтверджених обома джерелами (`kadastrovakarta` + `postcode_in_ua`), та `6` підтверджених вулиць сіл-тезок (`с. Дубина`: `вул. Високогірна`, `вул. Лісова`; `с. Решнівка`: `вул. Миру`, `вул. Садова`, `вул. Шевченка`; `с. Залісся`: `вул. Центральна`), а також `21` виключення для вулиць однойменних сіл інших громад (`с. Залісся`: 17, `с. Писарівка`: 4); `ambiguous_in_rem` у черзі рев'ю зменшено з `27` до `0`.
- **Тести:** додано [`tests/unit/test_street_verifier.py`](tests/unit/test_street_verifier.py), а також тести для `split_house_tokens()`, мультипідчергового UI/API інспектора та tooltip панелі у [`tests/unit/test_houses.py`](tests/unit/test_houses.py), [`tests/unit/test_subqueues_engine.py`](tests/unit/test_subqueues_engine.py), [`tests/unit/test_panel.py`](tests/unit/test_panel.py), локальні тести `local-inspector/tests/test_sources_and_modern.py` і `local-inspector/tests/test_app_and_export.py` (каталог `local-inspector/` поза репозиторієм).

### Виправлено та змінено
- **[`src/core/status.py`](src/core/status.py), [`src/core/eventlist.py`](src/core/eventlist.py), [`src/runners/run_emergency.py`](src/runners/run_emergency.py), [`src/runners/run_planned.py`](src/runners/run_planned.py), [`.github/workflows/emergency.yml`](.github/workflows/emergency.yml), [`.github/workflows/planned.yml`](.github/workflows/planned.yml):** додано м'який періодичний heartbeat (`--heartbeat-minutes 120` для `emergency` та `180` для `planned`) у режимі `--quiet-noop`, щоб `status/<contour>.json` оновлював `last_checked_at`/`last_success_at` навіть за тривалої відсутності змін без запису зайвих `.html.gz`.
- **[`data/reference/address-rules.json`](data/reference/address-rules.json) (`AQ-6`, `пров. Польовий`):** додано правило `sk-typo-polovyi-bare` (`пров. Польовий` → `пров. 1 Польовий`) та зафіксовано підтвердження відсутності окремого бульвару Острозького у примітках правил `sk-typo-bul-ostrozskoho` і `sk-typo-bul-space-ostrozskoho`.
- **[`src/core/houses.py`](src/core/houses.py), [`src/core/subqueues/engine.py`](src/core/subqueues/engine.py) (`AQ-1`):** додано `split_house_tokens()` для безпечного склеювання розірваних комою пар «номер будинку, блок» (`13,б.1` → `13 блок 1`) без авто-прив'язки сирітських чи ланцюгових блоків.
- **`local-inspector/inspector/modern_views.py`, `local-inspector/inspector/app.py`, `local-inspector/inspector/static/app.js`, `local-inspector/inspector/static/styles.css`, `local-inspector/inspector/audit.py`, [`src/core/panel.py`](src/core/panel.py) (`AQ-3`, `AQ-4`, `AQ-5`, `AQ-7`):** додано бейджі `⚡×N` з tooltip та фільтр «Лише мультипідчергові», візуальне групування результатів пошуку за н.п., розділення KPI-карток рев'ю та виключень із поясненням `registry.json`, а також відображення `age_days` і `last_checked_at` довідника в інспекторі (файли `local-inspector/` — поза репозиторієм).

## Аудит якості адрес підчерг і проєкт звірки вулиць громади — 2026-12-16

### Додано
- **[`docs/22-subqueues-address-quality-and-street-verification.md`](docs/22-subqueues-address-quality-and-street-verification.md):** зафіксовано результати аудиту парсера `subqueues` (зріз 2026-12-07), пояснення мультипідчергових будинків та KPI інспектора, реєстр проблем і рішень `AQ-1`..`AQ-7` і проєкт офлайн-механізму звірки вулиць 67 н.п. громади (`street-verify`, етапи `E0`..`E6`).
- **[`docs/README.md`](docs/README.md), [`AGENTS.md`](AGENTS.md):** додано посилання на новий робочий документ `docs/22`.

## Розпізнавання PNG-заглушок техробіт і синхронізація `ST-3` із `maintenance` — 2026-12-14

### Виправлено
- **[`src/core/http.py`](src/core/http.py):** додано детекцію бінарних зображень-заглушок (`Content-Type: image/*` або magic bytes PNG/JPEG/GIF/WEBP на не-медійних URL HTML-сторінок, як під час техробіт `hoe.com.ua` `13.12`) як `source_state = "maintenance"` (`maintenance_image_stub`) замість хибного `layout_changed`; у `extract_maintenance_message()` захищено парсер від бінарних рядків.
- **[`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md), [`docs/21-stats-specification.md`](docs/21-stats-specification.md):** додано `maintenance` до задокументованого переліку `source_state`, що враховується в `telemetry_issues_count` (`ST-3`).
- **Тести:** додано тести PNG-заглушок техробіт у [`tests/unit/test_maintenance.py`](tests/unit/test_maintenance.py) і тест деградації `coverage` при `source_state = "maintenance"` у [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py).

## Штатна обробка технічних робіт на `hoe.com.ua` (`source_state = "maintenance"`) — 2026-12-10

### Додано
- **Контракти та термінологія:** додано значення `maintenance` до `enum.source_state` у [`schemas/status.schema.json`](schemas/status.schema.json), [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/07-data-contracts.md`](docs/07-data-contracts.md), [`docs/14-terminology.md`](docs/14-terminology.md) та runbook [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md).
- **Детектор техробіт у [`src/core/http.py`](src/core/http.py):** додано `detect_maintenance_reason()` (із захистом від хибних спрацювань на звичайних сторінках сайту та підтримкою формулювань «технологічні роботи» / «технічні роботи» / `503`) і `extract_maintenance_message()`; зупинка без зайвих ретраїв при виявленні заглушки.
- **Підтвердження `POST 405`/`503` у [`src/core/eventlist.py`](src/core/eventlist.py):** при `HTTP 405`/`503` на `POST /shutdown/eventlist` виконується 1 легкий `GET` на `shutdown_page` для підтвердження `maintenance`.
- **М'який код виходу `11` для `subqueues-sync`:** [`src/runners/run_subqueues_sync.py`](src/runners/run_subqueues_sync.py) та [`.github/workflows/subqueues-sync.yml`](.github/workflows/subqueues-sync.yml) фіксують `status="degraded"`, `source_state="maintenance"` без червоного падіння workflow.
- **Watchdog без спаму ([`src/core/watchdog.py`](src/core/watchdog.py), [`config.yaml`](config.yaml)):** 2-годинний grace-період (`maintenance_alert_after_minutes: 120`) та єдиний агрегований Issue `[source] hoe.com.ua: технічні роботи` (мітка `source-maintenance`) із автозакриттям після відновлення.
- **Панель моніторингу ([`src/core/panel.py`](src/core/panel.py)):** глобальний інформаційний банер про техроботи `hoe.com.ua` (із цитатою джерела й часом останньої успішної синхронізації) та нейтральний бейдж «Техроботи джерела».
- **Тести:** додано наскрізний набір unit-тестів [`tests/unit/test_maintenance.py`](tests/unit/test_maintenance.py).

### Виправлено
- **[`src/core/gpv/engine.py`](src/core/gpv/engine.py) та [`src/core/status.py`](src/core/status.py):** збереження `prev_details` (`seen_news_urls`, `gpv_etag`, `target_date`, `revision`) при збоях ГПВ, трекінг `details.maintenance_since` та разовий діагностичний `.html.gz` знімок при першому переході у `maintenance` або `layout_changed`.
- **[`.github/workflows/gpv-tomorrow.yml`](.github/workflows/gpv-tomorrow.yml) та [`src/core/panel.py`](src/core/panel.py):** у `gpv-tomorrow.yml` затримані резервні `schedule`-запуски поза вечірнім вікном (`18:00–23:59` Києва) пропускаються в кроці `dedup`; на панелі глобальний банер техробіт автоматично ховається, щойно свіжіший HTTP-контур підтвердив відновлення `hoe.com.ua` (`status == "ok"`).

## Фікс дедуплікації та `--quiet-noop` у `daily-rollover` — 2026-12-09

### Виправлено
- **[`.github/workflows/daily-rollover.yml`](.github/workflows/daily-rollover.yml):** у кроці `id: dedup` прибрано 3600-секундне обмеження, залишивши перевірку тієї самої календарної доби `Europe/Kyiv` (`LAST_KYIV_DAY == NOW_KYIV_DAY`), щоб затримані на 7–9 годин резервні `schedule`-запуски не створювали ранковий дублікат коміту (як 08–09.12), і додано прапорець `--quiet-noop`.
- **[`src/runners/run_daily_rollover.py`](src/runners/run_daily_rollover.py):** додано аргумент `--quiet-noop` (`write_noop_status=not args.quiet_noop`), щоб повторний виклик у ту саму добу без змін не перезаписував `data/status/rollover.json` і не обнуляв `archived`/`advanced`.
- **Тести й документація:** додано unit-тест і workflow-перевірки в [`tests/unit/test_rollover.py`](tests/unit/test_rollover.py) та [`tests/unit/test_workflows.py`](tests/unit/test_workflows.py); оновлено [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md).

## Специфікація статистики та синхронізація документації — 2026-12-07

### Додано
- **[`docs/21-stats-specification.md`](docs/21-stats-specification.md):** створено окрему нормативну специфікацію модуля аналітики `stats` (історичний підбір `archive/subqueues/`, інтервальна модель `ST-1` і DST, уніфікація адрес `ST-4`, ГПВ у будинко-годинах `ST-5`, формули `combined`/`by_okruh`/`affected_addresses_pct` `ST-6..ST-8`, деградація `coverage` за телеметрією `ST-3` та архітектура `analytics.py` + `stats_pipeline.py` `ST-13`).

### Змінено
- **Синхронізація документів проєкту:** оновлено [`docs/05-gpv-specification.md`](docs/05-gpv-specification.md) (`bind_date` `[anchor−14д, anchor+8д]`), [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md) (`dedup` для `daily-rollover.yml` та зняття застарілих позначок плану), [`docs/09-testing-and-quality.md`](docs/09-testing-and-quality.md) (інваріанти Хвиль 1–2), [`docs/10-consumer-guide.md`](docs/10-consumer-guide.md) (новий розділ §10 для читання `stats` і зняття позначок «у плані»), [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md), [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md), [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md), [`docs/README.md`](docs/README.md) та [`README.md`](README.md).

## Хвиля 2 аналітики `stats`: інтеграція `subqueues`, `combined`, округи та `stats_pipeline` — 2026-12-07

### Додано
- **Схеми та контракти (`schema_version: "1.0"`):** розширено [`schemas/stats-daily.schema.json`](schemas/stats-daily.schema.json) і [`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json) полями `affected_addresses_pct` (`ST-8`), `telemetry_issues_count` (`ST-3`), ГПВ будинко-годинами (`affected_houses` / `affected_houses_week`, `total_house_hours`, `avg_hours_per_house` / `avg_hours_per_affected_house`, `registry_reference_version` — `ST-5`), та опційною секцією `combined` (`ST-6`) з `by_okruh` (`ST-7`). Синхронізовано [`terminology/terms.yaml`](terminology/terms.yaml), [`docs/14-terminology.md`](docs/14-terminology.md) і [`docs/07-data-contracts.md`](docs/07-data-contracts.md).
- **[`src/core/analytics.py`](src/core/analytics.py):** реалізовано `SubqueuesRegistryIndex` і чистий розрахунок `ST-5` (з урахуванням мультипідчергових будинків), `ST-6` (`GPV ∪ emergency ∪ planned` без подвійного підрахунку), `ST-7` (`by_okruh`), `ST-8` (`affected_addresses_pct`), та `ST-3` (`telemetry_issues_count` і зниження `coverage` з `complete` до `partial` при збоях телеметрії).
- **[`src/core/stats_pipeline.py`](src/core/stats_pipeline.py) (`ST-13`):** винесено I/O-пайплайн аналітики з [`src/core/rollover.py`](src/core/rollover.py) із завантаженням історичної версії `archive/subqueues/<date>_<sha>.json.gz` на добу `D` (`ST-12`), `operational/telemetry/<date>.jsonl` і профілю старостинських округів (`community-profile.json`).

### Змінено
- **[`.github/workflows/daily-rollover.yml`](.github/workflows/daily-rollover.yml):** додано крок дедуплікації `id: dedup` для тригера `schedule` (cooldown `3600` с у межах тієї самої доби Києва), щоб прибрати повторні запуски після перенесення часу крону без ризику пропуску `00:05` після `23:05`.
- **Тести:** додано інтеграційні й регресійні тести Хвилі 2 у [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py), [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py) та [`tests/unit/test_workflows.py`](tests/unit/test_workflows.py).

## Хвиля 1 точності `stats` (`ST-1`, `ST-4`) та фікс `bind_date` — 2026-12-05

### Змінено
- **[`src/core/analytics.py`](src/core/analytics.py):** реалізовано `ST-1` (для `state == "completed"` верхня межа інтервалу обмежується `min(resolved_at, ends_at)`) та `ST-4` (уніфікація ключів будинків через `houses.classify_house_token()` для усунення дублів на кшталт `28/1` і `28 / 1`).
- **[`src/core/gpv/grammar.py`](src/core/gpv/grammar.py):** розширено нижнє вікно `bind_date()` до `[anchor-14, anchor+8]`, щоб застарілі архівні сегменти `D-2` на сторінці ГПВ (інцидент `2026-12-03`) прив'язувалися до своєї минулої дати й не спричиняли хибні `attention`-алерти.
- **Тести та беклог:** додано unit/regression тести у [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py), [`tests/unit/test_gpv_grammar.py`](tests/unit/test_gpv_grammar.py) і [`tests/integration/test_gpv_pipeline.py`](tests/integration/test_gpv_pipeline.py); оновлено статус `ST-1`, `ST-4` та інциденту `03.12` у [`docs/20-modernization-analysis-and-optimization.md`](docs/20-modernization-analysis-and-optimization.md).

## Ревізія й синхронізація документації — 2026-12-05

### Змінено
- **[`README.md`](README.md), [`docs/02-source-analysis.md`](docs/02-source-analysis.md), [`docs/05-gpv-specification.md`](docs/05-gpv-specification.md), [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md), [`docs/README.md`](docs/README.md), [`AGENTS.md`](AGENTS.md):** синхронізовано статус 7 діючих контурів (`subqueues-sync`, `stats`), оновлений розклад `emergency`/`gpv-tomorrow`, P1-кеш новин/умовний GET `304`, публікацію `AGENTS.md`/`.agents/` і посилання на `docs/20`.
- **[`docs/20-modernization-analysis-and-optimization.md`](docs/20-modernization-analysis-and-optimization.md):** позначено пункти, виконані в P0 (`5a53d91`) і P1 (`8973b0d`), збережено відкритий беклог для точності `stats` і подальших оптимізацій.

## P1-оптимізація HTTP-кешу, телеметрії та `schedule_advisor` — 2026-12-05

### Додано
- **Умовний GET і кеш URL новин у ГПВ ([`src/core/gpv/engine.py`](src/core/gpv/engine.py)):** збереження `seen_news_urls`, `gpv_etag`/`gpv_last_modified` і `news_list_etag`/`news_list_last_modified` у `status/gpv-*.json → details`; підтримка `304 Not Modified` і пропуск повторного завантаження та `polite_pause()` для вже опрацьованих новин тієї самої дати.
- **Метадані запуску в телеметрії:** у [`src/core/status.py`](src/core/status.py) (`append_run_telemetry`, `update_contour_status`) та тонких раннерах (`run_emergency`, `run_planned`, `run_gpv_today`, `run_gpv_tomorrow`, `run_subqueues_sync`, `run_daily_rollover`) додано передачу `run_id` (`GITHUB_RUN_ID`) і `trigger` (`GITHUB_EVENT_NAME`).

### Виправлено
- **[`tools/schedule_advisor.py`](tools/schedule_advisor.py):** виключено `stats` та однакові `run_id` із колізій (A1); додано окремий облік `attention_runs` і мережевих/парсингових `source_state` в помилках (A2); додано fallback затримки виявлення для `emergency` за `starts_at` при даті без часу в `created_at_source` (A3); додано зведення за `triggers` (A4) та поріг `--min-days-for-trim` = `14` днів (A6).

## P0-оптимізація кронів і операцій (Варіант Б) — 2026-12-05

### Додано
- **Quiet no-op режим (`--quiet-noop`):** у [`src/core/status.py`](src/core/status.py) (`skip_write_if_unchanged`), [`src/core/eventlist.py`](src/core/eventlist.py), [`src/core/gpv/engine.py`](src/core/gpv/engine.py) та CLI-раннерах (`run_emergency`, `run_planned`, `run_gpv_today`, `run_gpv_tomorrow`, `run_subqueues_sync`) реалізовано пропуск запису `status/*.json`, `operational/raw/*.html.gz` і телеметрії при чистому `ok`-прогоні без зміни даних чи `source_state` в межах тієї самої доби Києва.
- **Перевірка свіжості через Actions API:** у [`src/core/watchdog.py`](src/core/watchdog.py) (`CONTOUR_WORKFLOW_FILES`, `WorkflowRunsClient`, `RequestsGitHubActionsClient`) і [`src/runners/run_watchdog.py`](src/runners/run_watchdog.py) (`--check-actions-runs`) додано звірку свіжості контурів за останнім успішним запуском workflow у GitHub Actions.
- **Дедуплікація резервних `schedule`:** в опитувальних workflow додано крок `dedup` із cooldown-вікном (`10 хв` / `60 хв`) та зміщено резервні `cron` у [`gpv-today.yml`](.github/workflows/gpv-today.yml), [`gpv-tomorrow.yml`](.github/workflows/gpv-tomorrow.yml) і [`planned.yml`](.github/workflows/planned.yml).

### Змінено
- **[`src/core/rollover.py`](src/core/rollover.py):** fast-path у `ensure_rollover()` (`write_noop_status=False` і зняття обов'язкової вимоги `stats/weekly.json` у `_all_showcase_present()`) прибирає зайвий перерахунок `stats` і шум телеметрії `rollover`/`stats`.
- **[`.github/workflows/panel.yml`](.github/workflows/panel.yml):** прибрано `Watchdog` із тригерів та додано перевірку `should_deploy` (деплой GitHub Pages виконується лише при реальному коміті в гілку `data`).
- **[`config.yaml`](config.yaml) і [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md):** узгоджено вікна `emergency` (`06:02–23:02`, ніч `01:02`/`04:02`) та `gpv-tomorrow` (`20:00–23:45`), а також задокументовано політику Варіанта Б.

## Аналіз модернізації та пропозиції з оптимізації (`docs/20`) — 2026-12-04

### Додано
- **[`docs/20-modernization-analysis-and-optimization.md`](docs/20-modernization-analysis-and-optimization.md):** робочий звіт про реалізовані модулі `subqueues` і `stats`, емпірику телеметрії (30.11–04.12) та GitHub Actions, оцінку `tools/schedule_advisor.py` (дефекти A1–A6), окремий блок пропозицій для `stats` (ST-1…ST-13) та пріоритезовані пропозиції з оптимізації кронів, гілки `data`, панелі й `subqueues`. Код, схеми та `config.yaml` не змінено.

### Змінено
- **[`docs/README.md`](docs/README.md):** додано рядок `20` до індексу документів.

## CI fix (Варіант А): публікація `AGENTS.md`/`.agents/` та контроль `.gitignore` у `check_links.py` — 2026-12-03

### Змінено
- **[`.gitignore`](.gitignore):** прибрано `AGENTS.md` і `.agents/` (відтепер відстежуються в `main`), явно закріплено `local-inspector/` разом із `docs/15` та `docs/16` як локальні.
- **[`docs/README.md`](docs/README.md), [`docs/17`](docs/17-modernization-plan.md), [`docs/19`](docs/19-core-docs-transformation.md):** замінено відносні посилання на локальні файли (`local-inspector/*`, `docs/15`, `docs/16`) на текстові згадки кодом та оновлено примітку про публікацію.
- **[`tools/check_links.py`](tools/check_links.py):** додано перевірку через `git check-ignore`, щоб локальний лінтер ловив посилання на gitignored-цілі так само строго, як GitHub Actions CI.

## Етап 5: інтеграція `subqueues-sync` у `watchdog`, панель і CI — 2026-12-03

### Додано
- **GitHub Actions:** [`.github/workflows/subqueues-sync.yml`](.github/workflows/subqueues-sync.yml) (`cron: "48 3,12 * * *"`, `workflow_dispatch` із `accept_mass_change`/`dry_run`, коректна обробка exit-коду `10` без збою кроку, публікація `data/status/*` при збоях без копіювання `subqueues_rules/`).
- **Панель моніторингу:** секція `6. Довідник підчерг (subqueues)` у [`src/core/panel.py`](src/core/panel.py) з віком даних, покриттям, останніми змінами `changes.json` та виводом `subqueues-review.json` у блоці уваги.

### Змінено
- **[`src/core/watchdog.py`](src/core/watchdog.py):** додано 7-й контур `"subqueues-sync"` у `WATCHDOG_CONTOURS` і `_slots_for_day()`; спеціальний алерт `guard_failed` із підказками по зниклих н.п. та `--accept-mass-change`.
- **[`src/core/panel.py`](src/core/panel.py):** картка `"subqueues-sync"` у світлофорі та копіювання вітрин `subqueues/` у Pages-сайт із фільтрацією внутрішнього `state.json`.
- **[`.github/workflows/panel.yml`](.github/workflows/panel.yml):** додано тригер `"Subqueues Directory Sync"` до `workflow_run.workflows`.
- **Тести:** оновлено [`tests/unit/test_watchdog.py`](tests/unit/test_watchdog.py), [`tests/unit/test_panel.py`](tests/unit/test_panel.py), [`tests/unit/test_workflows.py`](tests/unit/test_workflows.py) і [`tests/integration/test_acceptance.py`](tests/integration/test_acceptance.py).

## Етап 4: рушій `subqueues`, запобіжники, `run_subqueues_sync` та ротація історії — 2026-12-03

### Додано
- **Довідник і завантаження:** [`src/core/subqueues/overlay.py`](src/core/subqueues/overlay.py) (`SubqueuesOverlay`, `Base + Overlay` із `rules_sha256`) та [`src/core/subqueues/fetch.py`](src/core/subqueues/fetch.py) (discovery `.xlsx` на сторінці ГПВ без хардкоду `GPV6`, percent-encoding URL, `Referer`, `ETag`/`Last-Modified` → `304 Not Modified`).
- **Запобіжники:** [`src/core/guards.py`](src/core/guards.py) (`evaluate_subqueue_guards` — 7 перевірок: унікальність ключів, валідність `SUBQUEUE_IDS`, покриття `67/67` н.п. з fuzzy-підказками, `min_addresses_ratio_vs_prev`, `max_vanished_streets_ratio`, `max_churn_ratio`, `max_review_ratio` і прапорець `--accept-mass-change`).
- **Чистий рушій і серіалізатор:** [`src/core/subqueues/engine.py`](src/core/subqueues/engine.py) (імутабельний `street_id` з ескалацією `8 → 12` hex, автодетектор перейменувань вулиць `>= 80%`, 2-прогінний анти-шум `miss_count`, `bootstrap_state_from_registry`) та [`src/core/subqueues/serialize.py`](src/core/subqueues/serialize.py) (`write_subqueues_outputs`, архівація `.json.gz`).
- **CLI-раннер:** [`src/runners/run_subqueues_sync.py`](src/runners/run_subqueues_sync.py) (`--local-xlsx`, `--dry-run`, `--accept-mass-change`, exit-коди `0`/`10`/`1`/`2`).
- **Тести:** [`tests/unit/test_subqueues_fetch.py`](tests/unit/test_subqueues_fetch.py), [`tests/unit/test_subqueues_guards.py`](tests/unit/test_subqueues_guards.py), [`tests/unit/test_subqueues_engine.py`](tests/unit/test_subqueues_engine.py).

### Змінено
- **HTTP і вітрини:** [`src/core/http.py`](src/core/http.py) (підтримка HTTP `304 Not Modified`), [`src/core/storage.py`](src/core/storage.py) (реєстрація `subqueues/{tree,registry,changes}` у `SHOWCASE_DATASETS`).
- **Ротація історії:** [`src/core/rollover.py`](src/core/rollover.py) (`prune_subqueues_history` — обрізання `changes.json` > 30 днів зі збереженням притриманої останньої хвилі та очищення `archive/subqueues/*.json.gz` із мінімум 2 версіями).
- **Термінологія:** переведено `process.subqueues_sync` у `canonical` у [`terminology/terms.yaml`](terminology/terms.yaml), регенеровано [`docs/14`](docs/14-terminology.md), оновлено [`docs/07`](docs/07-data-contracts.md) §13.

## Етап 3: контракти `subqueues`, OOXML-читач і єдиний класифікатор будинків — 2026-12-03

### Додано
- **JSON-схеми:** [`schemas/subqueue-tree.schema.json`](schemas/subqueue-tree.schema.json), [`schemas/subqueue-registry.schema.json`](schemas/subqueue-registry.schema.json), [`schemas/subqueue-changes.schema.json`](schemas/subqueue-changes.schema.json), [`schemas/subqueue-state.schema.json`](schemas/subqueue-state.schema.json), [`schemas/subqueue-review.schema.json`](schemas/subqueue-review.schema.json), [`schemas/subqueue-excluded.schema.json`](schemas/subqueue-excluded.schema.json) (Draft 2020-12).
- **Довідник правил `Overlay` (лише `main`):** [`data/reference/subqueues_rules/settlement-overlay.json`](data/reference/subqueues_rules/settlement-overlay.json) (67 н.п., прапорці `ambiguous_in_rem` для 4 сіл-тезок) та [`data/reference/subqueues_rules/house-rules.json`](data/reference/subqueues_rules/house-rules.json).
- **Безпечний OOXML-читач:** [`src/core/subqueues/xlsx.py`](src/core/subqueues/xlsx.py) на чистому stdlib `zipfile` + `lxml.etree` (ліміти zip-bomb/XXE, sparse `r`, `sharedStrings`, `inlineStr`, numeric `<v>` і порожні плейсхолдери, сувора перевірка заголовка й підчерги).
- **Єдиний класифікатор будинків:** [`src/core/houses.py`](src/core/houses.py) (5 житлових класів `house`, `house_frac`, `block`, `entrance`, `apartment` + `excluded` + `review`, контекстні правила `HouseRules`).
- **Тести:** [`tests/unit/test_subqueues_xlsx.py`](tests/unit/test_subqueues_xlsx.py) та [`tests/unit/test_houses.py`](tests/unit/test_houses.py) (параметризовані + Hypothesis).

### Змінено
- **Уніфікація парсерів адрес:** [`src/core/normalize.py`](src/core/normalize.py) (`normalize_houses`) делеговано до [`src/core/houses.py`](src/core/houses.py) зі збереженням повної об'єктивності та `ambiguous_range`; оновлено [`docs/04`](docs/04-address-editorial-rules.md) §2.3 та [`tests/unit/test_normalize.py`](tests/unit/test_normalize.py).
- **Контур і конфігурація:** додано контур `subqueues-sync` у [`schemas/status.schema.json`](schemas/status.schema.json) та [`src/core/status.py`](src/core/status.py); додано секції `subqueues` і `watchdog.subqueues-sync` у [`config.yaml`](config.yaml) та [`src/core/config.py`](src/core/config.py) зі зворотно-сумісними дефолтами.
- **Контракти та термінологія:** у [`terminology/terms.yaml`](terminology/terms.yaml) переведено 10 термінів/enum-ів `subqueues` у `canonical`; регенеровано [`docs/14`](docs/14-terminology.md); додано приклади всіх 6 схем у [`docs/07`](docs/07-data-contracts.md) §9.2; оновлено [`schemas/README.md`](schemas/README.md), [`tools/term_lint.py`](tools/term_lint.py), [`tools/validate_schemas.py`](tools/validate_schemas.py) і [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py).

## Етап 2: інтеграція модуля `stats` у `rollover`, `watchdog` і `panel` — 2026-12-03

### Додано
- **`src/core/rollover.py`:** `finalize_daily_stats`, `finalize_weekly_stats`, `_stats_ready`, `_sync_stats_for_date` — автоматична фіналізація `D-1`, backfill із 30-денних сирих архівів, тижнева агрегація `archive/stats/weekly/YYYY-Www.json`, Day-0 заглушки, захист заморожених тижнів (`recompute_frozen: true`) і self-healing до раннього виходу.
- **Тести:** [`tests/unit/test_analytics_rollover.py`](tests/unit/test_analytics_rollover.py) (Day-0, golden `Нд → Пн`, self-healing, missing/corrupt архіви, retention, frozen weeks).

### Змінено
- **`src/core/storage.py`:** зареєстровано `stats/daily` та `stats/weekly` у `SHOWCASE_DATASETS`.
- **`src/core/rollover.py`:** оновлено `_initialize_showcase`, `_all_showcase_present`, `prune_retention` (`stats_days`, `stats_weekly_weeks`), `run_rollover` (без змін у парсерах `emergency`/`planned`/`gpv-today`).
- **`src/core/watchdog.py`:** додано контур `"stats"` у `WATCHDOG_CONTOURS` та `_slots_for_day`.
- **`src/core/panel.py`:** додано картку `"stats"`, `_COPY_DIRS` (`"stats"`), секцію `5. Аналітика відключень` і прямі посилання на `stats/{daily,weekly}.json`.
- **Тести:** оновлено [`tests/unit/test_rollover.py`](tests/unit/test_rollover.py), [`tests/unit/test_watchdog.py`](tests/unit/test_watchdog.py), [`tests/unit/test_panel.py`](tests/unit/test_panel.py), [`tests/integration/test_acceptance.py`](tests/integration/test_acceptance.py).

## Етап 1: контракти й чисте ядро модуля `stats` — 2026-12-03

### Додано
- **JSON-схеми:** [`schemas/stats-daily.schema.json`](schemas/stats-daily.schema.json) та [`schemas/stats-weekly.schema.json`](schemas/stats-weekly.schema.json) (Draft 2020-12).
- **Чисте ядро аналітики:** [`src/core/analytics.py`](src/core/analytics.py) (`merge_intervals`, `build_daily_stats`, `build_weekly_stats`, `build_waiting_stats_placeholders`) з урахуванням `interval union`, `houses: []`, `ends_at: null`, `waiting`/`canceled` ГПВ, DST `23`/`25` год та `unique_houses_week` через set-union.
- **Тести:** [`tests/unit/test_analytics.py`](tests/unit/test_analytics.py).

### Змінено
- **Контур і конфігурація:** додано контур `stats` у [`schemas/status.schema.json`](schemas/status.schema.json) та [`src/core/status.py`](src/core/status.py); додано налаштування `stats`, `retention.stats_*` і `watchdog.stats` у [`config.yaml`](config.yaml) та [`src/core/config.py`](src/core/config.py) зі зворотно-сумісними дефолтами.
- **Контракти та термінологія:** у [`terminology/terms.yaml`](terminology/terms.yaml) переведено `field.data_available`, `field.coverage`, `enum.coverage`, `dataset.stats`, `process.stats` у `canonical`; регенеровано [`docs/14`](docs/14-terminology.md); додано приклади `stats/daily.json` і `stats/weekly.json` у [`docs/07`](docs/07-data-contracts.md) §9.1; оновлено [`schemas/README.md`](schemas/README.md), [`tools/term_lint.py`](tools/term_lint.py), [`tools/validate_schemas.py`](tools/validate_schemas.py) і [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py).

## Етап 0: спільний фундамент, узгодження плану та чистка довідників — 2026-12-03

### Додано
- **`src/core/constants.py`:** єдине джерело констант `SUBQUEUE_IDS` та `ALL_LIGHT_GRID_48` (реекспорт у `src/core/gpv/grammar.py` та `src/core/rollover.py`; прямий імпорт у `src/core/panel.py`).
- **`data/reference/community-profile.json`:** додано підтверджену власником **`вул. Красносільська`** у с. Красносілка (`UA68040390320027104`).
- **`data/reference/address-rules.json`:** додано правила `rename` для `бул.Острозького` та `бул. Острозького` → `вул. Острозького`.

### Змінено
- **Узгодження плану й документації:** [`docs/17`](docs/17-modernization-plan.md) (уточнено `tree.json` з `aliases`, `state.json` з `etag`/`last_modified`, єдиний `houses.py` на Етапі 3, `degraded` для 5xx/timeout, Етап 6 для `local-inspector`, актуальний стан після Етапу 0.8), [`docs/04`](docs/04-address-editorial-rules.md) (§2.2–§2.3), [`docs/10`](docs/10-consumer-guide.md) (§9), [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (`mypy src tools tests`).
- **Термінологія:** [`terminology/terms.yaml`](terminology/terms.yaml) (`enum.subqueue_id` → `canonical` із `code_refs: [src/core/constants.py]`), [`docs/14`](docs/14-terminology.md) (регенерація), [`terminology/naming-rules.md`](terminology/naming-rules.md) (§3.1 процеси `stats`/`subqueues-sync`, §4 правило мови докстрінгів), [`tools/term_lint.py`](tools/term_lint.py) (переведено на `src/core/constants.py`).
- **Профіль і префікси:** [`src/core/community.py`](src/core/community.py) та [`tools/profile_builder/build_profile.py`](tools/profile_builder/build_profile.py) (додано `алея` та `урочище`, прибрано авто-мапінг `бул.`/`б.` → `б-р`); [`data/reference/community-profile.json`](data/reference/community-profile.json) (`алея Хохтіф` без `вул.`, `вул. Кріпосний вал` без крапки з аліасом, `с. Попівці | урочище Новики` за Варіантом Б із `raw_variants`).
- **Ядро та тести:** [`src/core/rollover.py`](src/core/rollover.py) (`write_json_if_changed` для вітрин, `_parse_iso_week_stem()`, параметр `daily_archive_datasets` у `prune_retention()`), [`src/core/manifest.py`](src/core/manifest.py) (список дозволених статусів у `ValueError`, `schema_version` із payload), [`tests/unit/test_contracts.py`](tests/unit/test_contracts.py) (`REQUIRED_SCHEMAS.issubset`), нові тести у `test_community.py`, `test_normalize.py`, `test_manifest.py`, `test_rollover.py`.

## W5: фінальний аудит і закриття Етапу 0.8 — 2026-12-03

### Змінено
- **`docs/15`, `docs/16`:** банер `superseded by docs/17` (локальні документи, не публікуються).
- **`docs/17`:** Етап 0.8 → **виконано (W0–W5)**; заголовок/дата оновлені.
- **`docs/18` §11:** стан після Етапу 0.8 (закриті B1–B4/B6/B7-док/B9/B10/B11-док; код — Етап 0).
- **`docs/12`:** ADR-001…010, changelog 1.5 (Етап 0.8 завершено).
- **`docs/13` §9:** позначено, що критерій «жодних суперечностей» перевірено 2026-12-03.
- **`docs/19`:** W5 → виконано, статус «Етап 0.8 завершено»; `docs/README`, `AGENTS.md` (ADR-010).
- Код `src/`, схеми, `config.yaml` — **не змінювалися**.

### Перевірки (фінальний аудит)
- `ruff check`/`format`, `mypy src tools` та `mypy --strict src tests`, `pytest` (у CI; локально — частково ACL), `term_lint` (86 термінів, `SUBQUEUE_IDS` synced), `term_render --check`, `validate_schemas`, `check_links` (45 md), `check_i18n` (2 пари) — зелені.
- «Жодних суперечностей» для `docs/00–14` + `README`: старі твердження про «три парсери / 4 контури / поза скоупом / не надає мапінг» відсутні.

## W4: підготовка двомовності — 2026-12-03

### Додано
- **ADR-010 «Мовна політика»** ([docs/adr/0001](docs/adr/0001-architecture-and-owner-decisions.md)): uk — нормативне джерело, en — **похідний інформативний** переклад; ID/enum/статуси/шляхи не перекладаються; етапи B0–B3.
- **Інфраструктура перекладу:** [`po4a.cfg`](po4a.cfg), [`po/README.md`](po/README.md) (`po4a` — dev-only), [`terminology/glossary.uk-en.md`](terminology/glossary.uk-en.md) (глосарій + список «не перекладати»).
- **Пілот B1:** [`docs/en/README.md`](docs/en/README.md), [`docs/en/00-glossary-and-concepts.md`](docs/en/00-glossary-and-concepts.md), [`docs/en/01-charter-and-scope.md`](docs/en/01-charter-and-scope.md) з шапкою «informative translation; Ukrainian version prevails».
- **`tools/check_i18n.py`:** структурна перевірка пар `uk → en` без `po4a`; soft-fail крок у `ci.yml`.

### Змінено
- `docs/09` (CI-гейт `check_i18n`), `docs/17` V.2 (команда перевірки + soft-fail), `docs/19` (W4 → виконано), `docs/README`, `README.md`.
- Код `src/`, бойові схеми, `config.yaml` — **не змінювалися**; переклад не впливає на контракти.

### Перевірки
- `tools/check_i18n.py`, `tools/check_links.py`, `term_lint`, `term_render --check`, `validate_schemas`, `ruff`, `mypy src tools` — зелені.

## W3: операції, DoD/CI та приклади пошуку — 2026-12-03

### Додано
- **`docs/08`:** рядки `subqueues-sync` (`05:48`/`14:48`) і `stats` (у складі rollover); §4.1 **контракт `exit`-кодів** (`0`/`10`/`1`/`2`, коміт статусу завжди); watchdog-вікна, retention `archive/subqueues`/`archive/stats`, runbook XLSX-інцидентів.
- **`docs/09`:** синтетичний XLSX і XLSX/`stats`-фікстури, DST-доби `2026-03-29`/`2026-10-25`, property-інваріанти, оновлені CI-гейти, §8 — `local-inspector` поза CI/DoD.
- **`docs/10` §9.1:** приклади контракту пошуку (мультипідчерга, alias, село-тезка, `not_found`).
- **`docs/13`:** NFR-12 (XLSX-fetch: discovery/`ETag`/`--local-xlsx`), NFR-13 (OOXML без `openpyxl`).

### Змінено
- **`docs/17` V.2:** DoD вирівняно з фактичним CI (`mypy --strict src tests`, `ruff src tests tools`); `local-inspector` прибрано з DoD.
- **`tests/unit/test_manifest.py:87`:** анотація `dict[str, Any]` → `mypy --strict src tests` зелений.
- **`.gitignore`:** `pytest-of-*/`.
- `local-inspector/README.md` (контури, поза CI), `docs/19` (W3 → виконано), `docs/README`.
- Код `src/`, бойові схеми та `config.yaml` — **не змінювалися**.

### Перевірки
- `ruff check`/`format`, `mypy src tools`, `mypy src tests`, `pytest tests/unit/test_contracts.py` + `test_manifest.py`, `term_lint`, `term_render --check`, `validate_schemas`, `check_links` — зелені (повний `pytest` у пісочниці частково обмежений ACL тимчасових каталогів, не логікою).

## W2: терміни та контрактний фундамент — 2026-12-03

### Додано
- **Реєстр термінів (`terminology/terms.yaml`):** 17 нових записів зі статусом `proposed` — `term.address_subqueue_index`; поля `data_available`, `coverage`, `age_days`, `house_key`, `street_match`, `reference_version`, `source_sha256`; enum-и `enum.subqueue_id`, `enum.street_match`, `enum.subqueue_change_type`, `enum.house_kind`, `enum.coverage`; набори `dataset.subqueues`, `dataset.stats`; процеси `process.subqueues_sync`, `process.stats`.
- **`terms.schema.json`:** поле `data_branch`; дозвіл значень `enum.subqueue_id` (`"1.1"`…`"6.2"`).
- **`tools/term_lint.py`:** перевірки `code_refs` (для `canonical`), `data_paths` (окрім `data_branch`), `SUBQUEUE_IDS == enum.subqueue_id`, скан `status="..."` у `src/`.
- **`docs/07` §13:** каталог 8 запланованих схем `subqueue-*`/`stats-*`; `schemas/README` — примітка про `proposed`.
- **Приватність/ліцензія XLSX:** `docs/11` §1.3 (метадані `docProps`, заборона коміту сирого файла), `SOURCES.md` (XLSX-джерело + `sha256`), `NOTICE` (атрибуція XLSX).

### Змінено
- `terminology/terms.schema.json`, `terminology/terms.yaml` (`data_branch: true` для 17 термінів; виправлено мертвий `code_refs` `term.gpv`), `tools/term_render.py` (маркер `proposed`), [`docs/14`](docs/14-terminology.md) (регенерація), [`docs/07`](docs/07-data-contracts.md), [`docs/11`](docs/11-security-licensing-ethics.md), `docs/19` (W2 → виконано), `docs/README`.
- Код `src/`, бойові схеми `schemas/*.schema.json` (8 наявних) і `config.yaml` **не змінювалися**.

### Перевірки
- `tools/term_lint.py` — 86 термінів, 8/8 enum, `SUBQUEUE_IDS` synced; `tools/term_render.py --check`, `tools/validate_schemas.py`, `tools/check_links.py` — зелені.

## Підготовка до модернізації (docs-only) — 2026-12-02

### Додано
- **ADR-009** — ізольований довідник «адреса → підчерга» (`subqueues`) і похідна аналітика (`stats`) у [`docs/adr/0001-architecture-and-owner-decisions.md`](docs/adr/0001-architecture-and-owner-decisions.md).
- **Планування й ревізія:** [`docs/17-modernization-plan.md`](docs/17-modernization-plan.md) (Етап 0.8, `subqueues`, `stats`), [`docs/18-subqueues-readiness-review.md`](docs/18-subqueues-readiness-review.md) (факти, блокери, рекомендації), [`docs/19-core-docs-transformation.md`](docs/19-core-docs-transformation.md) (план трансформації документації), [`docs/README.md`](docs/README.md) (індекс документації).

### Змінено
- **Скоуп і документація:** [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md) (§3, §5.1, §5.2, §5.3), [`docs/02-source-analysis.md`](docs/02-source-analysis.md) (§3.4, §5), [`docs/10-consumer-guide.md`](docs/10-consumer-guide.md) (§1, §8, новий §9 «Пошук підчерги за адресою»), [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md) (§2, FR-17…FR-19, §6, §10), [`docs/00-glossary-and-concepts.md`](docs/00-glossary-and-concepts.md) (§1, §2, §4), [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md) (ADR-009, §12), [`README.md`](README.md), `AGENTS.md` (локальний).
- Контракти, схеми, `config.yaml`, `terminology/` і код **не змінювалися** — це наступні етапи `docs/17`.

### Перевірки
- `tools/check_links.py`, `tools/term_lint.py`, `tools/term_render.py --check`, `tools/validate_schemas.py` — зелені.

## Початкова робоча ітерація — 2026-11-30

### Додано
- **Довідники та контракти даних:**
  - JSON Schema Draft 2020-12 (`schemas/`), канонічний реєстр термінів (`terminology/terms.yaml`), верифікований профіль 67 населених пунктів громади (`data/reference/community-profile.json`), словники нормалізації та виключень.
- **Спільне ядро та добова ротація:**
  - Інжектований годинник (`Europe/Kyiv`), ввічливий HTTP-транспорт із backoff, XPath-селектори, атомарний запис JSON, канонічний SHA-256 маніфест (`data/manifest.json`) і self-healing `src/runners/run_daily_rollover.py`.
- **Адресні парсери:**
  - Парсер `/shutdown/eventlist`, нормалізатор вулиць і будинків, матчінг ідентичності `event_uid`, контурні runner-и `src/runners/run_emergency.py` і `src/runners/run_planned.py`.
- **ГПВ-двигун (12×48):**
  - Детерміністичний парсер і часовий двигун графіків (`src/core/gpv/grammar.py`, `modes.py`, `engine.py`) та runner-и `src/runners/run_gpv_today.py`, `run_gpv_tomorrow.py`.
- **Операційна автоматизація, моніторинг та інструменти якості:**
  - Віконний watchdog (`src/core/watchdog.py`, `src/runners/run_watchdog.py`), генератор статичної панелі GitHub Pages (`src/core/panel.py`, `src/runners/build_panel.py`), workflow-файли GitHub Actions (`.github/workflows/`) та orphan-гілка `data`.
  - Утиліти [`tools/quality_metrics.py`](tools/quality_metrics.py) і [`tools/replay_day.py`](tools/replay_day.py), приймальний набір `tests/integration/test_acceptance.py` та стандартні файли репозиторію ([`SECURITY.md`](SECURITY.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CHANGELOG.md`](CHANGELOG.md)).
