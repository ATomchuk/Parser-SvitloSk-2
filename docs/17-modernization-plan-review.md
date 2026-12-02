# 17-R. Огляд плану модернізації `docs/17` перед реалізацією

> Статус: **робоча ревізія / рекомендації, не нормативний документ** · Дата: 2026-12-02
> Об'єкт огляду: [`17-modernization-plan.md`](17-modernization-plan.md) («Єдиний план модернізації… модулі `subqueues` та `stats`», статус «затверджений майстер-план проєктування, реалізацію ще не розпочато»).
> Цей документ **нічого не змінює** в [`docs/17`](17-modernization-plan.md), `src/`, `schemas/`, `config.yaml`, `terminology/` чи `docs/00..16`. Це мої зауваження й пропозиції для власника та розробників.
>
> Нормативні джерела істини лишаються: `schemas/*.schema.json` > `terminology/terms.yaml` + `naming-rules.md` > `docs/01`, `docs/adr/`, [`AGENTS.md`](../AGENTS.md).

---

## 0. Метод і перевірена база

Прочитано й звірено:

- Увесь [`docs/17`](17-modernization-plan.md) (Частини 0, I, II, III, IV, V, Додаток А).
- [`AGENTS.md`](../AGENTS.md), `docs/00..16`, `docs/adr/0001-architecture-and-owner-decisions.md` (ADR-001…008), `schemas/README.md`, `schemas/*.schema.json`, `terminology/terms.yaml` + `terms.schema.json` + `naming-rules.md` + `docs/14`.
- `src/core/**` (`rollover`, `status`, `watchdog`, `panel`, `manifest`, `storage`, `config`, `community`, `normalize`, `http`, `clock`, `identity`, `gpv/*`), `src/runners/*`.
- `tools/*` (`validate_schemas`, `term_lint`, `term_render`, `check_links`, `profile_builder`, `spike_hoe`, `replay_day`, `quality_metrics`, `schedule_advisor`).
- `local-inspector/**` (`inspector/sources.py`, `audit`, `history`, `day_view`, `app`, `cli`, `exporter`, `pyproject`, README), окреме `.venv`.
- `.github/workflows/*`, `tests/**`, `config.yaml`, `pyproject.toml`, `requirements.txt`, `.agents/skills/*`, `.gitignore`, `CONTRIBUTING.md`, `CHANGELOG.md`, `SOURCES.md`, `NOTICE`, `SECURITY.md`.
- Реальний офіційний файл `tmp/subqueues_audit/Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx` (OOXML-структура, `sharedStrings`, `docProps`, ключові токени), значення якого звірено напряму.

**Базовий стан репо станом на 2026-12-02 (перевірено запуском):**

| Перевірка | Результат |
|---|---|
| `.venv\Scripts\python.exe -m pytest -q` | зелено (усі тести; `tests/`) |
| `ruff check src tools tests` | зелено; `ruff format --check` зелено |
| `mypy src tools` (`strict=true` у `pyproject`) | зелено (38 файлів) |
| `mypy --strict src tests` | **1 помилка**: `tests/unit/test_manifest.py:87` `var-annotated` (`planned_upcoming` без анотації) |
| `ruff check src tools tests local-inspector` | **`local-inspector` НЕ чистий** (~36 знахідок `E501`/`B008`/`I001`); `local-inspector` — окремий пакет із власним `.venv`, `mypy` не покриває; CI його не лінтить |
| `tools/validate_schemas.py` | зелено (8 схем, приклади `docs/07`/`docs/03`, `config.yaml`, довідники) |
| `tools/term_lint.py` | зелено (69 термінів, 8/8 enum synced) |
| `tools/term_render.py --check` | зелено; `tools/check_links.py` зелено |

Схеми зараз: **8** (`address-rules`, `address-slice`, `community-profile`, `exclusions`, `gpv-slice`, `manifest`, `status`, `unrecognized-addresses`). План додає **+8** → **16**.

Git: лише гілка `main` локально; `docs/17-modernization-plan.md` поки **не закомічено**; `pytest-of-ATom/` у корені — незакомічений артефакт тестів (не в `.gitignore`); `local-inspector/` — окремий git-репо, прихований через `.git/info/exclude`.

---

## 1. Питання 1. Чи потрібно плану покращення / вдосконалення / попереднє доопрацювання

### 1.1. Загальний висновок

**План `docs/17` — це якісний, добре обґрунтований і детальний майстер-план.** Він правильно:

- Розводить два незалежні модулі: `subqueues` (ізольований довідник «адреса → підчерга», ЄДИНЕ джерело — офіційний XLSX, контур `subqueues-sync`, **не** чіпає `emergency`/`planned`/`gpv`) і `stats` (чисто похідна аналітика з наявних сирих архівів, **нуль** нових HTTP і кронів, єдиний writer `run_daily_rollover`, **нуль** `partial/*.json`).
- Закриває виявлені дефекти (дубль `SUBQUEUE_IDS`, `street_id` = хеш поточної назви, невизначений `state.json`, `guard_failed` ∉ `SourceState`, контури зашиті в код, `len==8`, крихкі парсери `YYYY-Www`, ранній вихід, що пропускає self-healing, `ends_at:null`, семантика ГПВ/DST/`canceled`, 30/12 retention, `atomic_write_json`→`write_json_if_changed`, `4-сегментні архіви`, `local-inspector`).
- Має жорсткі інваріанти, матрицю відмов, точний DoD, послідовність Етапів 0→5, трасування зауважень у Додатку А, і **правильно** закладає `contract-sync-checklist` + `subqueues-xlsx-audit`.
- Дотримується `AGENTS.md`: чисте ядро без `datetime.now`/мережі, мінімальний рантайм (**`openpyxl` заборонено**, `zipfile + lxml`), `Europe/Kyiv`, атомарний запис, канонічний SHA-256, один writer на файл, `data-branch`, заборона CAPTCHA/WAF, без персональних даних.
- **Етап 0A фактично пройдено (GO, 2026-12-02)** — я звірив реальний XLSX: `3 610` рядків, `3 607` даних, `12` аркуш-записів у ZIP, `67/67` н.п., `12` підчерг `<X.Y>. підчерга`, `t="s"` + `308` числових `<v>`, `<cp:lastModifiedBy>` з ПІБ (приватність), sha256, `860`/`2 747` (283 чужих н.п.), `750` унікальних `(н.п., вулиця)`, `14 739` токенів, `96` мультипідчергових. Твердження плану збігаються.

**Але перед початком реалізації план потребує цільового доопрацювання.** Я не вважаю його «готовим до коду» як є. Нижче — категорії.

### 1.2. Категорія A — блокери / критичні уточнення перед стартом Етапу 0

Це варто виправити в `docs/17` (або зафіксувати в ADR-009) **до** коду, бо зачепить контракти, CI та схеми.

| # | Суть | Поточний стан `docs/17` | Що уточнити |
|---|---|---|---|
| **A1** | **Суперечність скоупу з чинними документами** | §0.3 передбачає правки лише `docs/01`, `docs/11`, `SOURCES.md`, `docs/05/07/08/10/14`, `terms.yaml`, `naming-rules`. Але зараз `docs/01` §5.2 OUT містить «Реєстр «адреса → номер підчерги ГПВ»…» і «Парсинг XLSX/PDF «Черги на відключення»…»; `docs/02` §3.4 каже «Офіційні XLSX/PDF «Черги…» — поза скоупом (див. `docs/01` §5.2)»; `docs/13` §10 «Офіційні XLSX/PDF «адреса → підчерга» — поза скоупом» + §1 «набір із трьох парсерів» + §6 «4 контури даних + rollover»; `docs/10` §8 «Проєкт **не** надає мапінг «адреса → підчерга»»; `docs/01` §3 «три парсери»; `docs/00` §4 перелік контурів (5). | **Доповнити** §0.3 правками до `docs/02`, `docs/13`, `docs/00`, `docs/01` §3, `docs/12` (ADR-консолідація, число контурів), `docs/09`, `schemas/README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `AGENTS.md`. Критерій `docs/13` §9.1 «жодних суперечностей між документами». **Розрізняти явно**: (а) у зрізах `emergency/planned/gpv` адресного мапінгу до підчерг немає; (б) окремий ізольований `subqueues` читає **окремий** офіційний XLSX «Черги на відключення». Поточні `docs/02`/`docs/05` «PDF/XLS «Черги…» в `.post`/стрічці ігнорувати» **не** конфліктують — підкреслити. |
| **A2** | **Число контурів** | §0.1 п.6 + ріш.6А `subqueues-sync`; ріш.12Б `stats`; §IV `+ 7 контурів у status.schema.json`, «разом 7 контурів»; `WATCHDOG_CONTOURS`, `evaluate_all`. | Фактично **5** контурів (`emergency, planned, gpv-today, gpv-tomorrow, rollover`) + **`watchdog`** окремо (не контур статусу!). Після +2 → **7**. Уточнити: `schema.status.contour` enum 5→7; `ContourName`/`ALLOWED_CONTOURS` 5→7; `WATCHDOG_CONTOURS` 5→7; `watchdog` НЕ додається; `_slots_for_day` +2 гілки; `evaluate_all_contours` (фактична назва, не `evaluate_all`); панель `_CONTOUR_ORDER` 5→7; `local-inspector.CONTOUR_KEYS` 5→7; `panel.yml` `workflow_run` +1; `naming-rules` §3.1 +2 процеси. |
| **A3** | **`watchdog`-інваріант II.7 vs реальний код** | «будь-який статус контуру, відмінний від `ok` (включно з `attention`), інкрементує `consecutive_failures` і змушує watchdog тримати відкритим Issue»; `degraded` у рядку HTTP 5xx. | `status.py` інкрементує `consecutive_failures` для **всіх** не-`ok`. Але `watchdog.evaluate_contour_health` відкриває Issue: `error` — завжди; `attention` — завжди; `degraded` — **лише при `consecutive_failures>=3`**; + `stale_contour`/`stale_rollover`. Уточнити семантику `degraded` для `subqueues-sync` (або не використовувати `degraded`, як `docs/17` усюди окремо робить для `subqueues`; або змінити `watchdog`; або виправити текст). Зараз `stats`-`attention` (фізично відсутній архів D-1) + `subqueues-*` `error` — узгоджені. |
| **A4** | **Точність фактів про код** | Див. таблицю **B** нижче. | Кілька посилань на файли/рядки/символи розходяться з реальним станом (`rollover` `atomic_write_json`, `SUBQUEUE_IDS` джерело, `_TYPE_PREFIX_PATTERNS`, `evaluate_all_contours`, `mypy`, `ruff`, тест-файли). Слід прибрати, інакше рецензенти й `check_links`/`term_lint` дадуть шум. |
| **A5** | **DoD суворіше за CI** | V.2 `mypy --strict src tests` + `ruff check src tests tools local-inspector` + `ruff format`. | CI зараз `mypy src tools`, `ruff check src tools tests`, `ruff format --check src tools tests`, `pytest`. Зараз `mypy --strict src tests` має **1** помилку; `local-inspector` ruff **не** чистий + окремий `.venv`. **Рішення**: або підтягнути CI до V.2 + зачистити `local-inspector`, або зняти `local-inspector` з V.2. Зафіксувати 1-рядковий фікс `tests/unit/test_manifest.py:87`. |
| **A6** | **`config.yaml` міграція vs суворий `load_config`** | III.3 + IV `StatsConfig`, `SubqueuesConfig`, `retention.*`, `watchdog.*`; §`load_config` безпечні дефолти для **нових** полів. | Але `load_config` `_require_*` **без** дефолтів і `_require_mapping(raw,"retention"/"watchdog")`; `validate_schemas.REQUIRED_CONFIG_KEYS` (8); `config.yaml` сейчас без `subqueues`/`stats`. **Уточнити точний перелік ключів**, чи `subqueues`-секція має поля (timeout/retries/URL/…), `StatsConfig` поля, `retention`-ключі (`stats_days`,`stats_weekly_weeks`,`subqueues_changes_days`,`subqueues_archive_days`; що з `archive_days`?), `watchdog.subqueues-sync`/`stats`, + `REQUIRED_CONFIG_KEYS`, + `test_config`. **Таймаут**: `http.timeout_seconds=20`, план `subqueues-sync` каже `timeout_seconds:30`. Окремий `SubqueuesConfig` чи перевизначення `http`? |
| **A7** | **ADR-009 розміщення** | §0.2 «`docs/adr/0002-subqueues-and-analytics.md` (або доповнюється ADR-реєстр)», назва `ADR-009`. | Поточно один консолідований `docs/adr/0001-architecture-and-owner-decisions.md` з ADR-001…008; `docs/12` §… «ADR консолідовано у 0001»; `AGENTS.md` посилається на `0001`. **Обрати**: дописати `## ADR-009…` у `0001` (узгоджено з `docs/12`) **або** створити `docs/adr/0002-…` + оновити `docs/12`. Розбіжність номера файлу `0002` vs `ADR-009` усунути. `docs/01` §5.1/5.2-зміни = частина ADR-009. |
| **A8** | **Етап 0.4 — точність про `бул.Острозького`, `алея`, `Кріпосний вал.`** | §0.4.1 `алея`→canonical; §0.4.3 «у `address-rules.json` виправити `бул.Острозького`→`вул. Острозького`, нормалізувати відсутній пробіл після крапки»; §0.4.4 `вул. Кріпосний вал.`→`вул. Кріпосний вал`. | **Фактично**: `address-rules.json` має `б. Острозького`→`вул. Острозького`, **НЕ** `бул.Острозького`. `бул.Острозького` (без пробілу!) **є в реальному XLSX**, але не в `data/reference`. `_PREFIX_PATTERNS` (`community.py`) зараз має `бул.`→`б-р` + вимагає `\s+`; `rename_key` не канонізує префікс; `match_street` дасть `б-р Острозького`. `_PREFIX_PATTERNS` **нема `алея`**. Профіль має `вул. алея Хохтіф` (name `алея Хохтіф`, `raw_variants:["алея Хохтіф"]`). `community-profile` `type` — вільний string. **Точніше**: додати rename `бул.Острозького`→`вул. Острозького`; `\s*` замість `\s+` після крапки; розвести `б-р`→`б-р` і `бул.`→`вул.` (у громаді немає бульварів; зараз `бул.`→`б-р`); додати `алея`; profile `алея Хохтіф`. **Примітка**: `community-forge` скіл + `docs/04` §2.2 канонічні типи (`вул. пров. просп. пл. б-р`) теж треба оновити для `алея`. `вул. Кріпосний вал.` є і в XLSX, і в профілі. `вул. Красносільська` **є в XLSX**, у `с. Красносілка` профілю бракує (`UA68040390320027104`). `урочищеНовики, №1` **без пробілу** + `квад.7буд2`, у `с. Попівці`; патерн `\bурочище` (не `\bурочище\b`), не чіпаючи `вул. Новики`. |
| **A9** | **`_PREFIX_PATTERNS` vs фактична назва; `_TYPE_PREFIX_PATTERNS`** | §0.4 «`_PREFIX_PATTERNS` і `build_profile.py`». | `community.py` `_PREFIX_PATTERNS`; `build_profile.py` **`_TYPE_PREFIX_PATTERNS`** + `_TYPE_SUFFIX_PATTERNS`. Вирівняти назви. |
| **A10** | **`house` `kind`/`classify_house_token` проти `docs/04` та поточного `normalize_houses`** | `src/core/houses.py` `classify_house_token`, `normalize_houses`; 5 класів + `excluded` + `review`. | `src/core/houses.py` **новий** (не існує). `docs/04` має власну нормалізацію будинків у `normalize.py`. `docs/17` вимагає **не ламати** `emergency`/`planned`. Уточнити контракт: чи `houses.py` поверх `normalize_houses`, чи окремо лише для `subqueues`, чи `docs/04` оновити. `ambiguous_range` (`45-9`,`1-8`) у `docs/04` vs `review` у `subqueues`. Окремий підтип `entrance`, `block` окремо від `premises`, `apartment` суворо квартири, `house_frac`. Узгодити `kind`-enum `subqueues` vs `address_status`. |

### 1.3. Категорія B — розбіжності `docs/17` з фактичним станом репо (перевірено)

| `docs/17` каже | Фактично | Рекомендація |
|---|---|---|
| §0.6/§IV 0.6 `atomic_write_json` → `write_json_if_changed` у rollover; `manifest.py:38-43`; `rollover.py#L205-L254`. | `rollover.py` `_advance_*`, `_initialize_showcase`, `_archive_today_slice`, `update_contour_status` використовують **`atomic_write_json`**; `write_json_if_changed` застосовано лише в `refresh_manifest`. `manifest.py:38-43` `normalize_manifest_status` без списку дозволених. `prune_retention` `rollover.py:205-254`. `rollover.py` **781** рядок. | Перевірки плану вірні, але зараз не виконані; `ignore_keys` треба перевіряти (дефолт `{generated_at}`; `write_json_if_changed` порівняння з `read_json`). `rollover.py#L23-L37` `SUBQUEUE_IDS`+`ALL_LIGHT_GRID_48` там — **вони там є**, але `SUBQUEUE_IDS` **дублюється** ще в `grammar.py`. |
| §0.1 `SUBQUEUE_IDS` у `grammar.py#L22` + `rollover.py#L23-L37`. | `SUBQUEUE_IDS` **обидва**: `src/core/gpv/grammar.py:22` + `src/core/rollover.py:23`. `ALL_LIGHT_GRID_48` **обидва**: `grammar.py:37` + `rollover.py:37`. `panel.py` бере з `grammar`. `src/core/gpv/__init__.py` реекспортує. `src/core/constants.py` **не існує**. `enum.subqueue_id` у `terms.yaml` **немає** (8 enums). | Етап 0.1: зробити `constants.py` джерелом, реекспорт залишити (зараз сумісність через `gpv` та `rollover`+`panel`). Перевіряти ідентичність значень при консолідації. |
| §0.2 `term.gpv` `code_refs` `src/core/gpv_engine.py` → `src/core/gpv/`. | `terms.yaml:19` `src/core/gpv_engine.py`; `src/core/gpv_engine.py` **не існує** (`src/core/gpv/`). | Виправити. |
| §0.2 «26 шляхів гілки `data`» `data_branch`. | `terms.schema.json` **немає** `data_branch`. `data_paths`: **14** унікальних (18 термінів; 27 рядків з дублями; `data/reference/` — `main`, `data/archive/`, `data/operational/`, `data/status/`, `data/manifest.json`, …). Число **26** не підтверджено. `data/reference/subqueues_rules/` — `main`. | Додати `data_branch`, але **вивести список/число** з `terms.yaml` після додавання `subqueues`/`stats`/`archive`, не хардкодити `26`. Узгодити `data_branch` для `data/reference` (не в `data`!). `term_lint` `data_paths` перевірка пропускати `data_branch`. |
| §0.2 `term_lint` розширити. | `term_lint.py` зараз: uniqueness, `replaced_by`, enum↔schema (8), deprecated-scan `docs`. **НЕ** `code_refs`, **НЕ** `data_paths`, **НЕ** `SUBQUEUE_IDS==enum.subqueue_id`, **НЕ** `status="..."` scan. | Етап 0.2 як і задумано; `schema_checks` +2 (нові enums), allowlist меж. |
| §0.5 `REQUIRED_SCHEMAS`. | `test_contracts.py::test_all_schemas_valid` `assert len(schema_files)==8`; `validate_schemas.py` prints 8 + `docs/07` count; `schemas/README` «8». | Етап 0.5; далі `REQUIRED_SCHEMAS`+8; оновити `docs/07`, `docs/14`, `schemas/README`, `validate_schemas`, `test_contracts`, `CHANGELOG`. |
| §0.4 `_PREFIX_PATTERNS`; `build_profile.py`. | `_PREFIX_PATTERNS`; `_TYPE_PREFIX_PATTERNS`. | Див. A8/A9. |
| §0.3 `docs/05`, `docs/07`, `docs/08`, `docs/10`, `docs/14`, `docs/01`, `docs/11`, `SOURCES`. | Узгоджено, але бракує `docs/02`, `docs/13`, `docs/00`, `docs/12`, `docs/09`, `schemas/README`, `CONTRIBUTING`, `CHANGELOG`, `AGENTS.md`, `community-forge`. | Див. A1. |
| §IV `mypy --strict src tests`; `ruff … local-inspector`; `mypy src tools`. | `mypy strict=true` pyproject; CI `mypy src tools`; `ruff check src tools tests`; `local-inspector` окремий. | Див. A5. |
| §V `test_storage.py`, `test_status.py`, `test_manifest.py`, `test_config.py`, `test_gpv.py`, `test_analytics_rollover.py`, `test_analytics.py`, `test_subqueues_*`, `test_houses.py`, `test_subqueues_guards.py`, `test_storage.py`. | Існує `test_storage_status.py`, `test_gpv_grammar.py`, `test_clock_config_html.py`, `test_manifest.py`; **НЕ** `test_config.py`, `test_status.py`, `test_storage.py`, `test_gpv.py`. `test_rollover.py`, `test_contracts.py`, `test_community.py`, `test_normalize.py`, `test_watchdog.py`, `test_panel.py`, `test_workflows.py`. | Нові `test_analytics*`, `test_subqueues_*`, `test_houses`, `test_subqueues_guards`, `test_config`/`test_status`/`test_storage` — або вирівняти назви з фактичними. |
| §IV `docs/17`/`docs/16`, `docs/15`… | `docs/16` містить фрази «13 модулів…8 схем…5 workflow…не нормативний»; `docs/15` historical. | Ок (план > docs/15/16). |
| `evaluate_all`. | `watchdog.evaluate_all_contours`. | Вирівняти. |
| `panel.py` `_CONTOUR_ORDER`, `_COPY_DIRS`. | `_CONTOUR_ORDER` 5; `_COPY_DIRS` 6. | +`subqueues-sync`,`stats`; `_COPY_DIRS` +`subqueues`,`stats`. |
| `subqueues-sync.yml`. | Не існує. `test_workflows.DATA_WORKFLOWS` (5), `panel.yml` `workflow_run` (6 workflow names), `test_workflows` asserts `set(...)=={6}`. | +`subqueues-sync.yml`; +`DATA_WORKFLOWS`; `panel.yml` `workflow_run.workflows` +назва нового workflow; оновити `test_workflows`. `concurrency data-branch`, `workflow_dispatch`, `schedule`, `contents:write`. **`panel.yml` trigger vs `workflow name`**. |
| `daily-rollover.yml` `cp -f data/reference/*.json`. | Так. `subqueues_rules/` підкаталог не копіюється. `data/reference` у `main`. | План робить overlay лише `main`. Переконатися, що `subqueues`-раннер бере `data/reference` з `main`, не з `data_branch`. |
| `http.timeout_seconds=20`, `request_delay_ms[350,800]`, `retries=3`. | `config.yaml`. План `subqueues-sync` `timeout_seconds:30`, `300–1000`. | `SubqueuesConfig` або перевизначення; не мовчки припускати `30`. |
| `SourceState` не розширюють; manifest-enum не розширюють. | `http.py` `SourceState` 5; `status.schema` `source_state` 5+null; `manifest` `_STATUS_MAP` +`ok/waiting/stale/canceled/error`. | План `guard_failed` → `status=error,source_state=ok`. `degraded` — рівень контуру, не `source_state`. |
| `status` у `manifest`. | `normalize_manifest_status`. `subqueues`/`stats` `status:"ok"`/`waiting` → `ok/waiting`. `build_manifest` вимагає `payload["status"]`,`payload["generated_at"]`. | `subqueue-*`/`stats-*` + `generated_at`+`status`; `_STATUS_MAP`. |
| `tests/golden/`. | `tests/golden/`. Реальний XLSX **не комітиться** (`tmp/subqueues_audit` gitignored; `docProps` ПІБ!). | План 5А. `subqueues-xlsx-audit` guardrail. `.gitignore`. |
| `src/core/gpv/grammar.py`, `modes.py`, `identity.py`, `clock.py`, `rollover.py`, `watchdog.py`, `status.py`, `manifest.py`, `storage.py`, `panel.py`, `config.py`. | Реальні шляхи. `docs/04` `б-р`. `docs/05` PDF/XLS ignore. `apply_block`. `day_bounds`. `last_seen_at`. | Частково просто посилання. `docs/05` PDF/XLS. |
| `rollover.py:698-734`, `rollover.py:645`, `clock.py#L71`, `identity.py#L347`, `modes.py#L92-L101`, `watchdog.py#L356`, `status.py#L103-L108`, `manifest.schema.json#L27`, `community.py#L12-L21`, `community-profile.json#L204-205`, `local-inspector sources.py#L134-L139`, `#L145`, `test_contracts.py#L31-79`, `validate_schemas.py#L68-87`, `grammar.py#L22`. | Здебільшого збігаються (781-рядк. rollover; `modes` 125; `status`; `watchdog`). | Дрібний дрейф; `_route_json_path` 117-143; `test_contracts` 31-35; `validate_schemas` 67-99. Не критично, але прибрати. |

### 1.4. Категорія C — внутрішні суперечності / тонкощі самого `docs/17`

1. **«Нуль нових кронів» для `stats`, але `subqueues-sync` 2×/день.** Частина III `stats` не додає контуру/крону; Частина II `subqueues-sync` додає `05:48`+`14:48`. Не суперечність, але `docs/08` має відобразити обидва; `subqueues-sync` стартує `05:48`, `stats`/`subqueues` `prune` — у `daily-rollover` `00:03`.
2. **`subqueues-sync` `00:03` + `ensure_rollover()`.** `run_subqueues_sync` викликає `ensure_rollover()`. `subqueues-sync` о `05:48`. `run_daily_rollover` `00:03`. `concurrency data-branch`. `AGENTS.md` «інші runner-и лише `ensure_rollover()`». OK, але уточнити, що `subqueues` **не** пише `data/stats` і **не** пише зрізи `emergency/planned/gpv`, лише `data/subqueues/*` + `data/status/subqueues-*` + `data/archive/subqueues` + `manifest`. `prune_subqueues_history` лише в `run_daily_rollover`.
3. **`changes.json` retention в `prune_retention`.** `prune_retention` зараз prune `archive/{emergency,planned,gpv}` + `operational`. План додає `prune_subqueues_history` + `stats` retention + `archive/subqueues` + `archive/stats`. Слід чітко розвести функції та що викликається в `run_daily_rollover`, щоб не ламати існуючий `prune_retention`.
4. **`docs/17` §II.5 `source_state ∈ {http_error, blocked, layout_changed, empty}` + §II.7 `degraded`.** `SourceState` має 5; `degraded` = `StatusLevel`. Уточнити.
5. **`_initialize_showcase`.** План розширює Day-0 для `stats`, але не каже, чи `subqueues` підключається до `_initialize_showcase` / `_all_showcase_present` / `_stats_ready`. `_all_showcase_present` перевіряє 8 шляхів; `stats`-stubs додаються; `subqueues`-файли **не** частина showcase-гейту (окремий контур!). Рекомендую явно: `subqueues` **поза** `_all_showcase_present`; `stats` **в** гейті.
6. **`SHOWCASE_DATASETS`.** Додати `subqueues/{tree,registry,changes}`, `stats/{daily,weekly}` (4). `state.json`,`subqueues-*`-статуси,`archive/*` — **поза** маніфестом. План це каже, але слід перерахувати точно.
7. **`stats` `status` enum.** Верхній `status` `daily`/`weekly` ∈ `ok|waiting|stale|canceled|error`; `data_available`/`coverage` окремо. План це фіксує. `stats`-контур `ok|attention|error`.
8. **Години ГПВ у `stats`.** `wall_clock_capsules_30m`, `"0"=0.5`, `apply_block`, `waiting/stale/error`→`data_available=false`+`null`, `canceled`→`data_available=true` + фактичні пройдені `0`, `duration_semantics`. План 10А/9А. Уточнити у `stats-daily/weekly` схемі типи (`null` vs `0`), `coverage`, `source_slice_status`, `revision`.
9. **`stats` `revision`.** `daily` `revision`, `gpv` `revision`, `is_final`, `finalized_at`, `observed_until_at`, `recompute_frozen`, `missing_days`, `weekly` `_parse_iso_week_stem`. Узгодити з `manifest`.
10. **Тижневе `recompute_frozen`.** `weekly_recompute_weeks:4` (`stats`-секція) + `retention.stats_weekly_weeks:12` + `recompute_frozen` для тижнів поза 30-денним вікном. План 11А. Слід пояснити взаємодію `weekly_recompute_weeks` і `stats_weekly_weeks`, і `recompute` для останніх N тижнів. **Чи `stats.weekly_recompute_weeks` має дефолт 4 і чи реалізовано?** План каже ключ, але `analytics`/`rollover` логіку «перерахунок останніх 4 тижнів» детально не описує.
11. **`terms.yaml` `since`.** Нові терміни `since: "1.0"`? `stats`-схеми `schema_version 1.0`. Не критично.
12. **`docs/17` `docs/18`.** Додаток А.2 згадує «чернетка `docs/18`», але `docs/18` немає, і `docs/17` єдиний. OK, але прибрати посилання/зафіксувати, що це історична чернетка.
13. **`docs/17` `evaluate_all`.** Фактично `evaluate_all_contours`. 
14. **`subqueues` `_prefix` `бул.`.** Див. A8. План «у м. Старокостянтинів бульварів немає» + `_PREFIX_PATTERNS` `бул.`→`б-р`. Зараз конфлікт.

### 1.5. Категорія D — що в плані недостатньо / варто додати

- **Точні файли + diff для `_prefix`, `house`, `rollover`, `watchdog`, `panel`, `local-inspector`, `terms`, `config`, `workflows`, `tests`.** План має «Радіус ураження», але деякі символи не збігаються (див. B).
- **`terms.yaml`/`terms.schema` деталі** для нових термінів/enum `subqueue_id`, `street_match`, `change_type` `subqueue_changed/added/removed`, `house kind`, `coverage`, `data_available`, `contour` +2, `data_branch`, +`SHOWCASE`, `state`, `subqueues_*`. Слід перелічити.
- **Контракт `subqueues` `state.json` `bootstrap_state_from_registry`.** Є в матриці, але не як окремий DoD/алгоритм; `schema_version` `1.0→2.0` migration. `miss_count` 2-прогінне. `street_renamed` 80% + `>=3`. `street_id` `st-<8>`→`st-<12>`. `address_key`. `id_derivation`. `aliases`. `key_at_creation`/`current_key`.
- **Безпека XLSX-URL.** `fetch.py` `urllib.parse.quote(..., safe="/")`, `Referer`, `User-Agent`, 2 GET, `Retry-After`, `ETag/Last-Modified`, `--local-xlsx`, `HoeTransport`. **XLSX-URL discovery** на GPV-сторінці `hoe.com.ua` `Content/Uploads/GPV6/xls/...`: звідки береться актуальне посилання, `robots.txt`, ліміти; fallback ручне завантаження; ніколи CAPTCHA/WAF bypass. (`hoe-source-spike`.)
- **`subqueues` `houses` excluded/review точний контракт.** `garage/box/premises/pole/road_km`, нежитлові дужки; `review` токени `a/b/c`,`45-9`,`47 (1)`,`8 масив 8`,`б`,`46-`,`1/1/144`,`ambiguous_range`,`unverified_street`; `kind` vs `address_status`; `normalize_houses` `_LETTER_SUFFIX_RE`, `_AMBIGUOUS_RANGE_RE`, `_LATIN_TO_CYR_UPPER`, `_TECH_HOUSE_TOKEN_RE`. `house-rules.json`.
- **`docs/11` + `SOURCES` + NOTICE + `docs/04` privacy/license** для XLSX: атрибуція, умови використання, `docProps/core.xml` `<cp:lastModifiedBy>` ПІБ **не комітити**, мінімізація адресного набору, дисклеймер, «не офіційний сервіс», `LICENSE-DATA`. `docs/11` §1.3 «проєкт не обробляє персональні дані» — уточнити щодо XLSX-метаданих.
- **`local-inspector`.** Фактично окремий пакет + власний `.venv` + ruff-нечистота + `CONTOUR_KEYS`/`SLICE_KEYS`/`ARCHIVE_DATASETS`. Уточнити скоуп Етапу 0.7/5; `docs`/`local-inspector` гейти; `local-inspector` не в CI; README «5 контурів».
- **`AGENTS.md`.** Мінімальний рантайм + нормативні джерела + Етап... **`AGENTS.md` зараз НЕ забороняє XLSX**, але `docs/01` забороняв. Оновити `docs/01` має достатньо; `AGENTS.md` §… «гілки/контури» можна розширити +`subqueues`/`stats`. `AGENTS.md` синхронний правило 4 (+`docs/14`, `docs/07`, `terms`).
- **`CHANGELOG.md`.** Кожна зміна схеми + контуру → запис; `contract-sync-checklist` вимагає.
- **`docs/15`/`docs/16`.** historical; позначити, що `docs/17` supersedes для `subqueues`/`stats`.
- **Тести `mypy`/`ruff`.** Див. A5 + `test_manifest.py:87`.
- **`pytest-of-ATom/`, `.coverage`, caches.** `.gitignore` + прибрати з-під `git`. `tmp/subqueues_audit` gitignored. `pytest-of-ATom` у корені не ігнорується.
- **`tests/golden` синтетичний XLSX.** Хелпер `zipfile + lxml`, мінімальний; `sharedStrings`,`inlineStr`, sparse `r`, numeric `<v>`, `.xls`/HTML, zip-bomb, XXE. `tmp/` реальний лише локально.
- **`stats` backfill/`_stats_ready`.** `stats` +`weekly`; `revision`; `recompute_frozen`; `recompute` vs `retention`. Self-healing **без** повторної ротації. `backfill`. `Day-0`.
- **`stats` `by_settlement`, `top_settlements`, `peak_day`, `days`, `missing_days`, `canceled`, `coverage`.** Деталізація схем; `avg_hours_per_house`=`0` vs `null`; `max_hours_settlement`; `streets_without_house_numbers`; `houses:[]`. `affected_settlements`. `unique_houses_week` set-union. `emergency`+`planned` окремо, не сума.
- **`docs/08`/`docs/13`.** cron `subqueues-sync`, `stats`, retention, watchdog, `subqueues-sync.yml`, external cron + GitHub schedule `48 3,12` DST, `concurrency`, `workflow_dispatch`. `NFR` `docs/13`. `docs/13` `XLSX` §10 + §1. 
- **`docs/09`.** DST 23/25 `2026-03-29`,`2026-10-25`; `ends_at:null`; `canceled`; `interval union`; `houses:[]`; `state_at_rollover`; `D-1`; `catch-up`; `recompute_frozen`; `mypy strict tests`; `REQUIRED_SCHEMAS`; synthetic XLSX.
- **`docs/04`.** `алея`, `бул.`, `б-р`, `address-rules`,`exclusions`; `subqueues` окремо (не `unverified_street` профільний). `docs/06`. `docs/00`. 
- **`docs/07`.** `subqueue-*`,`stats-*`, контури +2, `manifest`, `retention`, `archive/stats`, `state`, `subqueues-review/excluded`, `subqueues-sync`, `stats`; `validate_schemas` examples +`docs/07`. `docs/07` `source_state`,`status`.
- **`docs/14` + `naming-rules`.** regen `term_render`. +`data_branch`,+enum,+datasets,+processes `subqueues-sync`,`stats`,`run_subqueues_sync`. `enum.subqueue_id`. `docs/00`. `community-forge`/`subqueues-xlsx-audit`/`hoe-source-spike`.
- **`docs/17` `_initialize_showcase`.** `stats` + `subqueues` Day-0. 
- **`docs/03`.** 67, `б-р`, `алея`, no geometry, `Base+Overlay`, `subqueues_rules`. `community-forge`. `docs/04`. 
- **`docs/10`.** `subqueues`,`stats` consumer; `schema_version`; `docs/10` §8. `manifest`. `docs/11`.
- **`docs/05`.** `subqueues` reads separate XLSX; GPV `PDF/XLS` ignore; `SUBQUEUE_IDS`. `subqueue-*`. `docs/05` `term`. 
- **`docs/02`.** `subqueues` XLSX scope. `docs/02` §3.4. `docs/02`. `robots`. 
- **`docs/06`.** `subqueues` не змінює `address_status`; `houses` normalize for stats; `docs/04`. 
- **`docs/01` §3** «три парсери». **`docs/13` §1** «три парсери» + `NFR-02` + `FR`. `docs/13` §5. **`docs/00`.** `docs/09`. `docs/12`. `schemas/README`. `CONTRIBUTING`. `README`. `CHANGELOG`. 
- **`docs/17` `contract-sync-checklist` reference** `.agents/skills/...`. ok.

### 1.6. Категорія E — скоуп-суперечності з чинними документами (перелік)

| Документ | Що суперечить `docs/17` |
|---|---|
| `docs/01` §3 | «набір із трьох парсерів» → +`subqueues`,+`stats`. |
| `docs/01` §5.1 | бракує `subqueues`, `stats`. |
| `docs/01` §5.2 | «Реєстр «адреса→підчерга»…» + «Парсинг XLSX/PDF «Черги…»» OUT → замінити точним розмежуванням. |
| `docs/02` §3.4 | «Офіційні XLSX/PDF «Черги…» поза скоупом». |
| `docs/02` §3.3/§5.2-посил. | PDF/XLS noise vs `subqueues` XLSX. |
| `docs/05` §3.4 | PDF/XLS `.post` ignore — уточнити, не `subqueues`. |
| `docs/10` §8 | «не надає мапінг адреса→підчерга». |
| `docs/13` §1 | «три парсери». |
| `docs/13` §6 | «4 контури + rollover» → 7. |
| `docs/13` §10 | «XLSX/PDF адреса→підчерга поза скоупом». |
| `docs/13` NFR-02/`docs/09`/`CONTRIBUTING` | `mypy src tools`, `ruff …`, `mypy strict`. |
| `docs/12` | ADR консолідація `0001` vs `docs/adr/0002`; число контурів. |
| `docs/00` §4 | перелік 5 контурів. |
| `schemas/README` | «8 схем»; `len==8`. |
| `naming-rules` §3.1 | +`subqueues-sync`,`stats`; `watchdog`. `_PREFIX_PATTERNS`…; `алея`. |
| `community-forge` скіл | канонічні типи; `SOURCES`; `алея`. |
| `docs/11` §1.3 | «проєкт не обробляє персональні дані» vs XLSX `docProps`. |
| `docs/04` §2.2 | типи `вул. пров. просп. пл. б-р` + `алея`. |
| `local-inspector` README | «5 контурів». |
| `docs/16`/`docs/15` | «13 модулів, 8 схем, 5 workflow, не нормативно». |
| `AGENTS.md` | нормативні джерела/контури; `docs/01` XLSX. |

### 1.7. Категорія F — машино-перевірюваний DoD та CI (V.2 + `contract-sync-checklist`)

Кожен етап + фінальний PR зараз вимагає (V.2). Але:

- `mypy --strict src tests` — **зараз 1 помилка** (`test_manifest.py:87`); CI `mypy src tools`. → зафіксувати + вирівняти CI.
- `ruff check src tests tools local-inspector` + `ruff format` — **`local-inspector` не чистий**; окремий `.venv`; CI не лінтить. → зачистити або прибрати з V.2.
- `pytest` шляхи: `tests/unit`,`tests/integration`,`tests/golden`; `pytest-of-ATom`; `local-inspector/tests` окремо. 
- `tools/validate_schemas.py`, `term_lint`, `term_render --check`, `check_links`. `REQUIRED_SCHEMAS`. `docs/07`. `schemas/README`. `CHANGELOG`.
- `contract-sync-checklist` (існує) — застосовувати на кожній схемі/контурі. Але скіл **вже** припускає Etap0/`subqueues`/`stats` + `data_branch` + `SubqueuesConfig`/`StatsConfig` + `src/core/constants.py`, яких ще немає. 
- **`docs/17` принцип §5 «на етапі планування нічого не міняти»** vs `docs/17` **незакомічений**. → закомітити `docs/17` спочатку. Попереднє доопрацювання = окремий PR на `docs/17`, потім Етап 0.

### 1.8. Категорія G — рекомендоване попереднє доопрацювання (pre-implementation checklist)

Перед Етапом 0 рекомендую **окремий PR-1 «docs/17 refinement + scope reconciliation»** (без коду):

1. Закомітити `docs/17`. Уточнити вердикт/версію.
2. Застосувати правки A1 (документи-скоуп + `docs/02`,`13`,`00`,`12`,`09`,`10`,`schemas/README`,`CONTRIBUTING`,`CHANGELOG`,`AGENTS`,`community-forge`,`naming-rules`,`docs/04`).
3. Уточнити A2 (контури 5→7, `watchdog`, `evaluate_all_contours`, `naming-rules`, `local-inspector`, `panel`, `panel.yml`, `test_workflows`).
4. Уточнити A3 (`degraded` vs `attention` vs `error`, `watchdog`). 
5. Уточнити A6 (`config` повний перелік, `SubqueuesConfig`,`StatsConfig`,`retention`,`watchdog`, `http` timeout, `REQUIRED_CONFIG_KEYS`, `test_config`).
6. Уточнити A7 (ADR-009 розміщення). 
7. Уточнити A8/A9/A10 (`бул.`,`алея`,`Кріпосний`,`Красносільська`,`урочище`, `_PREFIX_PATTERNS`,`_TYPE_PREFIX_PATTERNS`, `docs/04`, `community-forge`, `house`/`kind`, `docs/04` vs `normalize_houses`, `ambiguous_range` vs `review`). 
8. Уточнити §1.4 C (особливо C3,C5,C6,C10,`subqueues` `state`,`schema_version` migration,`fetch` discovery, `degraded`, `_all_showcase_present`,`_stats_ready`, `SHOWCASE`).
9. Зафіксувати `stats-*.schema.json`, `subqueue-*.schema.json` деталі + `terms` + `docs/07` + `docs/14` + `validate_schemas` + `REQUIRED_SCHEMAS`.
10. Вирівняти DoD/A5 (`mypy strict tests` + 1 fix; `local-inspector`; CI; `test names`; `test_workflows`; `REQUIRED_SCHEMAS`; `CHANGELOG`).
11. `docs/11`,`SOURCES`,`NOTICE`,`docs/01 §5`, `docs/04`, `docs/13`, `docs/09`, `docs/08`, `docs/10`, `docs/05`, `docs/06`, `docs/00`, `docs/12`, `docs/02`, `docs/14`, `naming-rules`. 
12. `docs/15`/`docs/16`. 
13. `pytest-of-ATom`,`.gitignore`, `tmp`, `tests/golden`, raw XLSX, `docProps`, no secrets.
14. `hoe-source-spike` + `subqueues-verify` v2 scope (не v1). `robots.txt`. 
15. **`AGENTS.md` invariants** review. `AGENTS.md` + `community-forge` + `contract-sync-checklist` + `subqueues-xlsx-audit` sync.

Потім Етап 0 (як у плані). **Етап 0A вже GO.** `subqueues`-код — лише після Етапу 0. `stats`-Етапи 1–2 незалежні від `subqueues`; `subqueues` Етап 3+ залежить від Етапу 0. `stats` можна починати після Етапу 0 паралельно з `subqueues`, але **єдиний writer `run_daily_rollover`**, `rollover` зміни (Етап 2 + Етап 4) координувати в одному PR, `concurrency data-branch`, `mypy strict`.

---

## 2. Питання 2. Які скіли / навички / MCP-сервери потрібні для реалізації

Коротко: **для v1 (`subqueues` XLSX + `stats`) не потрібен жоден новий MCP-сервер і жоден браузер/Playwright у рантаймі.** Використати наявні проєктні скіли + існуючий мінімальний стек. Нижче детально.

### 2.1. Наявні проєктні скіли `.agents/skills/` (уже у репо)

| Скіл | Статус | Навіщо в цьому плані | Зауваження |
|---|---|---|---|
| [`contract-sync-checklist`](../.agents/skills/contract-sync-checklist/SKILL.md) | існує; `docs/17` V.1 посилається | Кожна нова/змінена схема, enum, контур, `SHOWCASE`, `terms`, `docs/07`,`docs/14`,`validate_schemas`,`term_lint`,`test_contracts`,`CHANGELOG`. | Використовувати **обов'язково** на Етапах 0,1,3,4,5. Скіл **вже припускає** `data_branch`, `REQUIRED_SCHEMAS`, `src/core/constants.py`,`enum.subqueue_id`,`SubqueuesConfig`,`StatsConfig`, яких ще немає → спочатку Етап 0. Гард `SourceState`/`manifest` не розширювати. Узгодити `_PREFIX…`. |
| [`subqueues-xlsx-audit`](../.agents/skills/subqueues-xlsx-audit/SKILL.md) | існує; `docs/17` посилається + Етап 0A | Офлайн-аудит реального XLSX `tmp/subqueues_audit/`, `sha256`, OOXML, `67/67`, 4 села-тезки, токени, `guards`, `--accept-mass-change`, `layout_changed`/`guard_failed`. | `docs/17` Етап 0A пройдено за цим скілом. Перед релізом v1 + при `layout_changed`. Гард `openpyxl`, zip-bomb `<=8MB`,`<=40MB`,`<=500`, XXE, `r`, numeric `<v>`, `sharedStrings`,`inlineStr`, `D`, `Referer`. **Не комітити** сирий XLSX, `docProps` ПІБ. Текст скіла місцями можна виправити (кодування/формулювання, `_PREFIX…`, `бул.`). |
| [`hoe-source-spike`](../.agents/skills/hoe-source-spike/SKILL.md) | існує; `docs/17` **не** посилається | Живий `hoe.com.ua`: `robots.txt`, `GET /shutdown/all`, `POST /shutdown/eventlist`, GPV `.post`, новини; захоплення сирих фікстур `tests/fixtures/raw/<name>/` + `meta.json`. `tools/spike_hoe.py`. | **Не для v1 `subqueues` runtime.** Рекомендую для: (а) підтвердження живого XLSX-URL discovery `Content/Uploads/GPV6/xls/...`, `Referer`, `User-Agent`, не-403 на GH Actions (`subqueues-sync` `--local-xlsx` fallback); (б) `robots.txt` + ліміти; (в) **беклог v2 `subqueues-verify`** (`GET /settlements`,`/streets/{id}`,`/houses/{id}`,`POST /shutdown-queues`, ≤150–180 req, ≥1с, `robots.txt`, `data/status/subqueues-verification.json`, без автозаміни XLSX). Гард **no CAPTCHA/WAF bypass**. Посилання додати в `docs/17`. |
| [`community-forge`](../.agents/skills/community-forge/SKILL.md) | існує; `docs/17` **не** посилається | `community-profile.json` 67 н.п., KATOTTG, НАІС №26, міськрада, OSM-полігони без геометрії, РЕМ; `_PREFIX`, `SOURCES`, `docs/04`, `schemas`. | `docs/17` Етап 0.4 править профіль + додає `data/reference/subqueues_rules/` (Base+Overlay). Канонічні типи скіла (`вул. пров. просп. пл. б-р`) + `docs/04` треба +`алея`. `SOURCES` +XLSX-джерело. **Гард**: runtime без зовнішніх карт; ніколи не комітити геометрію; `ADR-008`. |

**Рекомендовані нові скіли (запропонувати, не обов'язково v1):**

- `subqueues-schema` / розширення `contract-sync-checklist`: checklist для `subqueue-*.schema.json`, `subqueues` `state`, `changes`, `review/excluded`, `terms`, `docs/07`, `validate_schemas`, `REQUIRED_SCHEMAS`. (Наразі `contract-sync-checklist` досить, але згадує їх — слід забезпечити, що вони виникнуть.)
- `stats-contract` / `rollover-change`: checklist для `stats-*.schema`, `rollover`, `_stats_ready`, `recompute_frozen`, `SHOWCASE`, `watchdog stats`, DST/`ends_at`, `canceled`, `open_ended`, single-writer. (Частково `contract-sync-checklist`.)
- `house-classifier`: `classify_house_token`, `normalize_houses`, `_AMBIGUOUS_RANGE_RE`, `_LETTER_SUFFIX_RE`, excluded/review, `docs/04`, synthetic XLSX. (План `test_houses.py`.)
- `xlsx-ooxml-safe-read`: узагальнити `subqueues-xlsx-audit` `xlsx.py` запобіжники. 
- `watchdog-contour-add`: checklist для +контур (`status`,`watchdog`,`panel`,`config`,`schema`,`terms`,`panel.yml`,`test_workflows`,`naming-rules`,`local-inspector`,`docs/08`). 
- `kyiv-dst-stats`: DST 23/25, `day_bounds`, `wall_clock_capsules_30m`, `ends_at`,`canceled`,`interval union`,`open_ended`. 
- `data-branch-publish`: `data`, `concurrency`, `write_json_if_changed`, `manifest`, `docs`… (частково `AGENTS.md`).

### 2.2. Навички агента (OpenCode harness skills) — що завантажувати для мене

У моєму середовищі доступні скіли. Для цього плану доречні:

- `contract-sync-checklist` (`skill` tool) — синхронізація контрактів. **(рекомендовано завантажувати на етапах схем.)**
- `subqueues-xlsx-audit` — аудит XLSX. **(завантажити для Етапу 0A/перед v1.)**
- `hoe-source-spike` — живий `hoe.com.ua`, v2. **(завантажити для перевірки `fetch`/`robots`.)**
- `community-forge` — довідники. **(завантажити для Етапу 0.4.)**
- `browser` — OpenCode in-app browser. **Лише для мене**, не для прод-рантайму: перегляд `hoe.com.ua`, рендер панелі GitHub Pages, **ручне** завантаження XLSX при стійкому HTTP 403/WAF (`--local-xlsx`). **Не обходити CAPTCHA/Turnstile/WAF.**
- `opencode` — конфіг OpenCode/MCP/скіли. Якщо вирішимо додавати dev-MCP. 
- `report` — повідомлення про баг OpenCode. Не для плану.
- `automation` — можливо для **локальних** нагадувань/checkbacks. **Не заміна** `.github/workflows/*.yml` cron + `cron-job.org` + `watchdog`. `subqueues-sync`/`stats` — GitHub Actions, не `automation`.
- (`webfetch`/`websearch`, `subagent`, `generate_image`/`generate_video`, `execute`, `shell`, `read/write/edit/grep/glob`, `question`) — доступні; `websearch` доречний для v2 research; решта не впливає на архітектуру.

**Важливо:** скіли — це інструкції для агента, **не** рантайм-залежності. Проєкт має власний `.agents/skills/` + OpenCode `skill` tool. Жоден скіл не додає `openpyxl`/MCP у бойовий рантайм.

### 2.3. MCP-сервери

**Фактичний стан:** у проєкті **немає** конфігурованого MCP — немає `.mcp.json`, `opencode.json` `mcp`, `.opencode/`, MCP-серверів у `pyproject`/`requirements`. `local-inspector` — **окрема FastAPI-аплікація** (`127.0.0.1`, власний `.venv`, `uvicorn`, `git data branch`, SQLite `state/snapshots.sqlite3`), **не MCP**. `watchdog` використовує **GitHub REST API напряму** (`requests`, `GITHUB_TOKEN`, `GitHubIssueClient` Protocol + `RequestsGitHubIssueClient`) — **без MCP**. HTTP — **інжектований `HttpTransport`** + `requests`. Рантайм мінімальний: `requests`,`lxml`,`PyYAML`,`tzdata`; **ADR-001**, `docs/13 NFR-02`, `AGENTS.md`, `docs/01 §5.2`: **без браузерів (Playwright/Selenium), без MCP, без викликів LLM у рантаймі**.

**Чи потрібні MCP-сервери для v1 `subqueues` + `stats`?** **Ні.** Усі потрібні джерела читаються `requests`/`HttpTransport`/`urllib`; OOXML — `zipfile`+`lxml`; схеми — `jsonschema` (dev); GitHub Issue — REST. `subqueues-sync` у GitHub Actions. `stats` — чисто локальні сирі архіви. `local-inspector` читає `origin/data` через `git`, не MCP.

**Якщо все ж додавати MCP — лише dev-time, поза прод-рантаймом (опційно, НЕ обов'язково для плану):**

| Можливий MCP | Навіщо | Обмеження |
|---|---|---|
| `filesystem` | редагувати `docs/`,`schemas/`,`terms`,`config`,`workflows`,`tests`. | Поза прод-рантаймом; `src/core`-інваріанти не порушувати. |
| `git` | `main`+`data`, PR, ревізії, `data`-гілка, перевірка `concurrency`. | Не торкатися `data` руками; `data` пише бот. |
| `github` | Issues/PR/`workflow_dispatch`, прогін `subqueues-sync.yml`, `watchdog` issues, `panel`. | **Секрети** (`PAT`,`GITHUB_TOKEN`) **не** в репо; мінімум `contents:write`/`issues:write`. Наразі REST достатньо. |
| `jsonschema`/`schema-validation` | `validate_schemas`, `term_lint`, `term_render`. | У проєкті вже `jsonschema[format-nongpl]`. |
| `fetch`/`http` | звірка живих `hoe.com.ua`. | **Тільки read-only**, `User-Agent`, rate-limit, **no CAPTCHA/WAF bypass**; **не** для прод-рантайму. |
| `sqlite`/`local-inspector` | інспекція `local-inspector/state/snapshots.sqlite3`. | Окремий пакет; не прод. |
| `context7`/`docs`/`websearch` | документація бібліотек (lxml, jsonschema, GitHub Actions). | Опційно для розробника. |

**Явно НЕ рекомендовано:** Playwright/Selenium/будь-який browser-MCP у рантаймі (`docs/01`,`docs/13`,`AGENTS`); `openpyxl`; MCP для `cron-job.org`/scheduling (GitHub Actions + `watchdog`, а не `automation`); LLM-MCP у парсері; будь-які MCP, що читають секрети/пишуть `data` повз `concurrency`/`write_json_if_changed`/`refresh_manifest`; MCP для CAPTCHA/WAF.

### 2.4. Компетенції / навички (hard skills), яких вимагає план

- Python **3.12** (`requires-python >=3.12,<3.13`, `.venv`, `uv`, `.python-version`, не system 3.14), типізація **mypy `--strict`**, `ruff` + `ruff format`, `pytest` + `hypothesis`, `pytest-cov`, `jsonschema[format-nongpl]`, `types-PyYAML`.
- Чисте ядро: **без** `datetime.now`/`sys.argv`/прямих мереж у `src/core`, інжектований `Clock`/`HttpTransport`, `Europe/Kyiv`, `day_bounds`, `format_iso`, `ensure_aware`. Детермінізм. Атомарний запис (`tempfile`+`os.replace`+`fsync`), `write_json_if_changed`, `write_gzip_json`, **канонічний JSON + SHA-256**, **один writer на файл**, `refresh_manifest`, `_STATUS_MAP`.
- **JSON Schema Draft 2020-12**, `additionalProperties`, `required`, `$defs`, `format`, `schemas/` sync (`contract-sync-checklist`), `terms.yaml`, `term_lint`, `term_render`, `docs/07`,`docs/14`,`docs/01`,`docs/13`,`docs/09`, `CHANGELOG`.
- **OOXML/XLSX без `openpyxl`:** `zipfile`, `lxml.etree` (`resolve_entities=False`,`no_network=True`,`huge_tree=False`,`dtd_validation=False`), `xl/workbook.xml`, `xl/_rels/workbook.xml.rels`, `xl/worksheets/sheet*.xml`, `xl/sharedStrings.xml`, `sharedStrings`,`inlineStr`,`t="str"`, numeric `<v>`, **`r` sparse cells**, колонка `D`, **zip-bomb** (`<=8MB`,`<=40MB`,`<=500`), **XXE**, HTML→`layout_changed`, `.xls`/`.ods`→`layout_changed`, **docProps/PII**, **zip-slip** (варто додати перевірку).
- **`urllib.parse.quote`** для кириличних шляхів, `Referer`, `User-Agent`, `Retry-After`, `ETag`/`Last-Modified`, `robots.txt`, **no CAPTCHA/WAF bypass**, `--local-xlsx`.
- **Українська адресна нормалізація:** NFC, апострофи, тире, `ё→е`, `_PREFIX_PATTERNS`, `canonicalize_street_prefix`, `match_settlement` (67 КАТОТТГ, `match_settlement`, `_SETTLEMENT_PREFIX_RE`, `parse_city_cell`, community tag, `_CITY_TAG_RE`), `match_street`, `rename`,`move_to_settlement`, `exclusions`, `unverified`, `address_status`, `raw_street`,`transformations`, **`house`/`house_frac`/`block`/`entrance`/`apartment`/`excluded`/`review`**, `house_key`,`base_house`,`raw_house`, `kind`, `ambiguous_range`, `_LETTER_SUFFIX_RE`,`_AMBIGUOUS_RANGE_RE`,`_LATIN_TO_CYR_UPPER`,`_TECH_HOUSE_TOKEN_RE`, `_natural_sort_key`, `normalize_houses`, `алея`,`бул.`,`б-р`, `KATOTTG`, `subqueues_rules` Base+Overlay, **no personal data**.
- **ГПВ `subqueues`:** `SUBQUEUE_IDS`, `ALL_LIGHT_GRID_48`, `wall_clock_capsules_30m`, `"0"=0.5`, `grid_48`, `intervals`, `apply_block`, `cancel_all`, `effective_time`, `clock_to_effective_slot`, `Europe/Kyiv`, `apply_block`, `modes.py`.
- **`stats`/DST/`rollover`:** `run_daily_rollover`, `run_rollover`, `ensure_rollover`, `D-1`,`D+1`,`catch-up`, `_advance_*`, `_archive_today_slice`, `write-once` raw archives, `filter_events_for_day`, `day_bounds`, `_event_intersects_window`, `starts_at`,`ends_at`,`resolved_at`,`last_seen_at`, `state`, `canceled`, `restored`,`completed`, **`ends_at:null` open-ended**, `interval union`, `houses:[]`, `emergency`+`planned` незалежно, `state_at_rollover`, `observed_until_at`, `data_available`,`coverage`, `is_final`,`revision`,`finalized_at`, `ISO week` `YYYY-Www`, `_parse_iso_week_stem`, `recompute_frozen`, `retention`, `_stats_ready`, self-healing, `_initialize_showcase`, **DST 23/25** (`2026-03-29`,`2026-10-25`), `clock`.
- **`status`/`watchdog`/`panel`/`data-branch`:** `StatusLevel`, `source_state`, `SourceState` (не розширювати), `manifest` `status`, `_STATUS_MAP`, `consecutive_failures`, `data_available`,`coverage`, `attention`,`degraded`,`error`,`ok`, `watchdog`, `_slots_for_day`, `_fixed_slots`, `_interval_slots`, `WATCHDOG_CONTOURS`, `_CONTOUR_ORDER`, `_COPY_DIRS`, `SHOWCASE_DATASETS`, `GitHubIssueClient`, `data-branch`, `concurrency`, `cancel-in-progress:false`, `workflow_dispatch`, `schedule`, GitHub Pages, `orphan data`, `data/reference` sync, `tmp/runs` artifacts, `GITHUB_TOKEN`/PAT, **`operational/runs` artifacts**, `operational/raw`,`operational/revisions`,`telemetry`.
- **GitHub Actions:** workflows, `uv`, `uv sync --frozen --no-dev`, `concurrency`, `permissions` least privilege, `secrets`, `workflow_run`, `panel`, `cron`, DST `cron`, external cron + GitHub `schedule` fallback, `watchdog`, `subqueues-sync`, `stats`.
- **Безпека/етика/ліцензії:** нічого поза авторизованим; `docs/11`, `docs/13`, `SECURITY`, `NOTICE`, `SOURCES`, `LICENSE`,`LICENSE-DATA`, `CC BY 4.0`, `MIT`, `ODbL`, КАТОТТГ, НАІС, hoe.com.ua, `ADR-008`, `ADR-009`, **XLSX attribution + terms**, **no PII**, `docProps`, `<cp:lastModifiedBy>`, `.gitignore`, raw не комітити, `no CAPTCHA/WAF`, `blocked`, `source_state`, `Retry-After`, `NFR`, `docs/01 §6`.
- **Документація/термінологія:** `docs/`, `terms.yaml`, `naming-rules`, `term_render`, `docs/14`, `check_links`, `ADR`, `docs/17`, `docs/07`, `docs/08`, `docs/13`, `CHANGELOG`, `CONTRIBUTING`, `AGENTS.md`, `schemas/README`, `SOURCES`, `README`, українська, **докстрінги англійською** (ріш.14А).

---

## 3. Питання 3. Мої зауваження та пропозиції щодо плану та проєкту в цілому

### 3.1. Сильні сторони (що не змінювати)

1. Архітектурний поділ `subqueues` (ізольований, окремий XLSX, окремий контур, окремий writer) ⊕ `stats` (чисто похідний, єдиний writer `run_daily_rollover`, нуль нових HTTP/кронів) — **правильний**. Відповідає `AGENTS.md` «збій сайту ≠ відключень немає», «один writer», «чисте ядро».
2. Договір «вітрини не чіпаються при збої» + `status`/`source_state` + `details`; `guard_failed` **не** новий `SourceState`. `SourceState`/`manifest`-enums не розширювати.
3. Безпечний OOXML **без `openpyxl`**, zip-bomb/XXE/sparse-`r`/`sharedStrings`+`inlineStr`+numeric/`layout_changed`, реальний XLSX-аудит + приватність `docProps`, синтетичні `tests/golden`, **no CAPTCHA/WAF**.
4. Імутабельний `street_id`, колізії `8→12 hex`, `id_derivation`, автодетект `street_renamed`, `aliases`, `miss_count` 2-прогінне, `Base+Overlay`, `ambiguous_in_rem` 4 села-тезки → `subqueues-review`, `street_match`, `new_in_xlsx`, `subqueues-excluded`, 67/67, `SUBQUEUE_IDS`, `exact matching`, no guessing.
5. `stats`-чесність: `ends_at:null` open-ended окремо (не `0`, не до півночі), `waiting`≠`0`, `canceled` `data_available=true` + фактичне, `interval union`, `houses:[]`, `emergency`+`planned` окремо, `state_at_rollover`, `observed_until_at`, `is_final`, `revision`, `catch-up`, `recompute_frozen`, `_stats_ready`, self-healing, DST, `wall_clock_capsules_30m`, `Europe/Kyiv`, `day_bounds`. `status` ∈ manifest-5 + `data_available`/`coverage`.
6. `terms`/`schemas` sync (`contract-sync-checklist`), `REQUIRED_SCHEMAS`, `term_lint`, `docs/14`, `CHANGELOG`. `AGENTS` invariants. `contract-sync-checklist` + `subqueues-xlsx-audit` skills already in repo.
7. `docs/17` «єдина точка істини», `ADR-009`, `docs/01` правки, Частина 0 «15 рішень власника», трасування Додаток А, `mypy strict`, `data-branch`, `concurrency`, `subqueues-xlsx-audit`, `GO` Етап 0A.

### 3.2. Конкретні зауваження з пропозиціями (пріоритезовано)

**P0 (блокери консистентності/контрактів):** A1, A2, A3, A4, A5, A6, A7, A8, A9, A10, `terms`, `schemas`, `mypy strict tests`, `local-inspector`, `test_workflows`, `REQUIRED_SCHEMAS`, `docs/02/13/00/10`, `commit docs/17`.

**P1 (точність/повнота):** C1–C14, D-список, `degraded`, `SubqueuesConfig`, `StatsConfig`, `retention`, `http`, `SHOWCASE`, `state`, `schema_version`, `_stats_ready`, `_all_showcase_present`, `prune`, `fetch`, `houses`, `docs`, `local-inspector`, `CHANGELOG`, `tests/golden`, `pytest-of-ATom`, `hoe-source-spike`, `community-forge`, `AGENTS`.

**P2 (полірка):** дрейф line-numbers, `docs/15/16`, нові скіли (§2.1), `docs/18`, `README`, `SECURITY`.

### 3.3. Що я пропоную додати / змінити (мінімально, сумісно з `AGENTS.md` та `contract-sync-checklist`)

- **PR-1 (docs-only refinement `docs/17` + scope reconciliation)** перед Етапом 0 (див. §1.8). Закомітити `docs/17`. 
- **Етап 0** за планом + додатково `docs/02/13/00/12/09/10/schemas/README/CONTRIBUTING/CHANGELOG/AGENTS/community-forge`, `mypy strict tests` fix, `local-inspector` policy, `test_workflows`, `test_config`. 
- **`terms.yaml`:** `enum.subqueue_id`, `street_match`, `change_type(subqueues)`, `house kind`, `contour +subqueues-sync,+stats`, `data_branch`, `dataset subqueues/*,stats/*,subqueue-*,stats-*`, `process subqueues-sync,stats,run_subqueues_sync`, `field`s; `data_paths` +`subqueues`,`stats`,`archive/stats`,`subqueues_rules`(main). `data/reference` **не** `data`. regen `docs/14`.
- **`schemas/`:** +8 Draft-2020-12 (`subqueue-{tree,registry,changes,state,review,excluded}`,`stats-{daily,weekly}`); строгий `additionalProperties`,`required`,`null`,`status` manifest-5, `schema_version`,`format`. `subqueues-*`,`stats`; не розширювати `SourceState`/`manifest`.
- **`config.yaml`+`config.py`:** `subqueues`,`stats`,`retention`+4,`watchdog`+2, `http`-виняток для `subqueues` (`timeout 30`), дефолти, `test_config`, `REQUIRED_CONFIG_KEYS`.
- **`status`/`watchdog`/`panel`/`local-inspector`:** +`subqueues-sync`,`stats`; `_slots_for_day`; `evaluate_all_contours`; `WATCHDOG_CONTOURS`; `_CONTOUR_ORDER`,`_COPY_DIRS`; `panel.yml`; `CONTOUR_KEYS`; `naming-rules`. Уточнити `degraded`.
- **`rollover`:** `write_json_if_changed`, `prune_retention` +`prune_subqueues_history`, `_stats_ready`, `_initialize_showcase`, `_parse_iso_week_stem`, `finalize_daily_stats`,`finalize_weekly_stats`, `SHOWCASE`, `atomic`… зберегти write-once raw, `_all_showcase_present`+stats, `subqueues` поза гейтом. `_STATUS_MAP`.
- **`houses.py`,`subqueues/*`,`analytics.py`,`guards.py`,`constants.py`.**
- **`docs/11`,`SOURCES`,`NOTICE`,`docs/01`,`docs/04`,`docs/02`,`docs/13`,`docs/00`,`docs/10`,`docs/08`,`docs/05`,`docs/06`,`docs/12`,`docs/09`,`docs/03`,`docs/07`,`docs/14`,`docs/15`,`docs/16`,`docs/17`,`AGENTS`,`schemas/README`,`CONTRIBUTING`,`CHANGELOG`,`README`,`local-inspector`.**
- **CI/DoD (V.2 + `contract-sync-checklist`).** `mypy strict`,`ruff`,`format`,`local-inspector`,`tests`,`REQUIRED_SCHEMAS`,`CHANGELOG`,`docs/14`,`docs/07`,`term`,`links`. `docs/17` reference `.agents/skills`.
- **`hoe-source-spike` + `community-forge`.**

### 3.4. Ризики, які план знижує, але варто підсилити

- **Розсинхрон документації** (`docs/13 §9.1`, `schemas` sync). Багато документів. → PR-1 + `check_links` + `term_lint` + `contract-sync-checklist`.
- **`stats` складність** (DST, `ends_at:null`, `canceled`, `open_ended`, `recompute_frozen`, `catch-up`, `revision`, `interval union`, `houses:[]`, `state_at_rollover`, `waiting≠0`, `canceled`, `unique union`, `emergency`+`planned`). → тести (DST `2026-03-29`/`2026-10-25`, `ends_at`, `canceled`, `open_ended`, `houses`, `catch-up`, `recompute`, `Day-0`, `self-heal`, `C1–C10`), `mypy strict`.
- **`subqueues` дані/приватність.** → `docProps`, no raw commit, `docProps`, `tests/golden`, `Base+Overlay`, no PII, `SOURCES`, `docs/11`, `ambiguous`, `review`, `guards`, `--accept-mass-change`.
- **`subqueues` source fragility / `blocked`.** → `layout_changed`, `SourceState`, `no CAPTCHA`, `--local-xlsx`, `Referer`, `percent-encoding`, `Retry-After`, `blocked`, `guard`, `watchdog`, `robots`. `docs/08` runbook. `hoe-source-spike`.
- **CI `mypy strict tests`, `local-inspector`, `test_workflows`.**
- **`config` strictness.** +`test_config`, дефолти.
- **`AGENTS.md`** ↔ `docs/01`. 

### 3.5. Що я перевірив і що НЕ перевіряв (чесність)

**Перевірено** (команди + читання + `git`): факти B/C; реальний XLSX ключові токени + `docProps` + sha256 + `12` entries + `3 610/3 607` + `67/67` + `12` `D` + `t="s"`/`308`; `apply_block`; `day_bounds`; `last_seen_at`; `normalize_manifest_status`; `atomic`/`write_json_if_changed`; `refresh_manifest`; `_STATUS_MAP`; `_prefix`; `profile`; `address-rules`; `exclusions`; `community-profile` 67 + `Красносілка` + `вул. алея Хохтіф` + `Кріпосний вал.`; `load_config`; `config.yaml`; `pyproject`; CI; `watchdog`; `panel`; `local-inspector`; `test_workflows`; `test_contracts`; `validate_schemas`; `term_lint`; `naming-rules`; `docs/01/02/04/05/06/07/08/09/10/11/12/13/14/15/16`; `AGENTS`; skills; `SOURCES`. Baseline `pytest`/`ruff`/`mypy`/`term_lint`/`validate_schemas`/`check_links` + `mypy strict tests`.

**НЕ перевірено** (чесно): живий `hoe.com.ua` у цій сесії (офлайн; `robots.txt`, реальний 403/WAF на GitHub Actions, актуальний XLSX-URL — підтвердити `hoe-source-spike`); поведінка GitHub Actions/DST/`concurrency` у реальному репо `data`; `local-inspector` runtime; `hypothesis` property-тести; `replay`; доступність `cron-job.org`; `po4a` v2; точний вміст майбутніх `subqueue-*.schema`/`stats-*.schema` (ще не написані); `tests/golden` XLSX-хелпер; `stats.weekly_recompute_weeks` реалізація. Ці твердження `docs/17` приймаю як планові, не як факти коду. **Достовірність версій бібліотек** — `uv.lock`, не звіряв окремо.

---

## 4. Стислий вердикт

- `docs/17` **потребує покращення / цільового доопрацювання, але НЕ переписування.** Фундамент, рішення власника, ADR-009, контракти-first, інваріанти, матриці, DoD, послідовність, прив'язка до `AGENTS` + `contract-sync-checklist` + `subqueues-xlsx-audit`, пройдений Етап 0A — сильні.
- **Попередня робота перед реалізацією:** окремий PR-1 `docs/17` refinement + scope reconciliation (див. §1.8, §3.3). Закомітити `docs/17`. Потім **Етап 0**. Етап 0A (GO) вже є.
- **Ключові корекції:** скоуп-документи (A1/E); контури 5→7 + `watchdog`-семантика (A2/A3); `degraded`; `SUBQUEUE_IDS`/`constants`; `_PREFIX_PATTERNS` vs `_TYPE_PREFIX_PATTERNS`; `алея`; `бул.Острозького` (реальний XLSX, немає в `address-rules`, `бул.`→`б-р`, `\s+`); `вул. Кріпосний вал.`; `вул. Красносільська`; `урочищеНовики`; `_TYPE…`; `house kind` vs `address_status`; `docs/04`; `config` strictness + `SubqueuesConfig`/`StatsConfig` + `http timeout 30`; `mypy strict tests` + 1 fix; `local-inspector` + `test_workflows` + `panel.yml` + `DATA_WORKFLOWS`; `REQUIRED_SCHEMAS` +8 + docs; `terms` + `data_branch` + `docs/14`; `docs/13/02/00/10/12/09/schemas-README/CONTRIBUTING/CHANGELOG/AGENTS`; `evaluate_all_contours`; `_all_showcase_present` vs `subqueues`; `SHOWCASE`; `prune`; `stats.weekly_recompute_weeks`; `subqueues` `state` + `schema_version`; `fetch` discovery; XLSX privacy/license; `hoe-source-spike` + `community-forge` + `contract-sync-checklist` + `subqueues-xlsx-audit`.
- **Скіли:** використати 4 наявні; розглянути нові (§2.1); **MCP не потрібен** для v1; опційно dev-MCP; **no Playwright/Selenium/MCP/LLM у рантаймі**; `openpyxl` заборонено; `automation` не заміна GitHub Actions.
- Цей документ — рекомендації. Рішення щодо формулювань та пріоритетів — за власником.

---

## Додаток. Ключові посилання

- [`docs/17-modernization-plan.md`](17-modernization-plan.md)
- [`AGENTS.md`](../AGENTS.md), `CONTRIBUTING.md`, `CHANGELOG.md`, `SOURCES.md`, `NOTICE`, `SECURITY.md`, `schemas/README.md`
- `docs/00..16`, `docs/adr/0001-architecture-and-owner-decisions.md` (ADR-001…008; +ADR-009)
- `schemas/*.schema.json`, `terminology/terms.yaml`, `terminology/terms.schema.json`, `terminology/naming-rules.md`, `docs/14-terminology.md`
- `src/core/rollover.py`, `status.py`, `watchdog.py`, `panel.py`, `manifest.py`, `storage.py`, `config.py`, `community.py`, `normalize.py`, `http.py`, `clock.py`, `identity.py`, `gpv/grammar.py`, `gpv/modes.py`, `gpv/engine.py`, `gpv/__init__.py`
- `src/runners/*`, `tools/*`, `tests/*`, `local-inspector/inspector/sources.py`, `local-inspector/pyproject.toml`
- `.github/workflows/*.yml`, `.agents/skills/contract-sync-checklist`, `.agents/skills/subqueues-xlsx-audit`, `.agents/skills/hoe-source-spike`, `.agents/skills/community-forge`
- `config.yaml`, `pyproject.toml`, `.gitignore`, `tmp/subqueues_audit/` (gitignored; реальний XLSX **не комітити**), `tests/golden/`
