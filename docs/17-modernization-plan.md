# 17. Єдиний план модернізації Parser-SvitloSk 2 (модулі `subqueues` та `stats`)

> Статус: **затверджений майстер-план проєктування (реалізацію ще не розпочато)** · Станом на: 2026-12-02 · Оновлено: 2026-12-03 (**Етап 0.8 виконано** — хвилі W0–W5 за [docs/19](19-core-docs-transformation.md); далі — Етап 0)
> Роль документа: єдина точка істини замість попередніх окремих чернеток планів та передреалізаційного розбору.
> Принцип проєктування: на етапі планування код (`src/`), схеми (`schemas/`), `config.yaml`, `terminology/` і чинні нормативні документи (`docs/00..16`, `docs/adr/`) не змінюються. Усі зміни вносяться строго за етапами цього плану.
> Публікація: архівні оцінки (`docs/15`, `docs/16`) та AI-інструкції (`AGENTS.md`, `.agents/`) у публічному репозиторії **не публікуються** (див. `.gitignore`); решта документів, включно з `docs/adr/`, доступна публічно.

---

## Частина 0. Затверджені рішення власника, межі проєкту та проєкт `ADR-009`

### 0.1. Зведена таблиця 15 затверджених рішень власника

| № | Питання | Затверджене рішення |
|---|---|---|
| **1** | Межі проєкту (`docs/01`) та Етап 0A | Офіційно включаємо ізольований набір «адреса → підчерга» (з XLSX `hoe.com.ua`) через новий `ADR-009` і оновлення [01-charter-and-scope.md](01-charter-and-scope.md). Старт коду `subqueues` відбувається **лише після проходження Етапу 0A** — офлайн-аудиту одного реального XLSX-файла у `tmp/subqueues_audit/`. |
| **2** | Черговість реалізації `subqueues` (2А) | **v1:** чистий XLSX-парсер (`tree.json`, `registry.json`, `changes.json`). **v2 (окремий беклог):** нічний API-верифікатор (`subqueues-verify`) після окремого дослідження живих endpoint-ів сайту та їхньої етики/лімітів. |
| **3** | Розділення статусу й службового стану `subqueues` (3А) | `data/status/subqueues-sync.json` лишається стандартним статус-файлом під єдиною [status.schema.json](../schemas/status.schema.json). Службовий стан (`miss_count`, призначені `street_id`, зафіксовані перейменування, хеш останнього XLSX) живе в окремому схемованому файлі `data/subqueues/state.json` з єдиним writer-ом (`run_subqueues_sync`). |
| **4** | Невідомі вулиці в новому XLSX (4А) | В однозначних н.п. громади — публікуються з позначкою `street_match: "new_in_xlsx"` і потрапляють у блок уваги; у селах-тезках (`ambiguous_in_rem: true`) — **не публікуються наосліп**, а відкладаються в `data/status/subqueues-review.json` на ручну перевірку. |
| **5** | Тестові XLSX-фікстури (5А) | У git (`tests/golden/`) комітиться **лише синтетичний** мінімальний `.xlsx` (згенерований тестовим хелпером на `zipfile + lxml`). Реальний файл перевіряється локально в `tmp/subqueues_audit/` (одноразово на Етапі 0A, перед релізом v1 і подієво при `layout_changed` або `guard_failed`). |
| **6** | Контур моніторингу `subqueues` (6А) | Один новий контур моніторингу — **`subqueues-sync`** (у `status.schema.json`, [status.py](../src/core/status.py), [watchdog.py](../src/core/watchdog.py), [panel.py](../src/core/panel.py)). Майбутній v2-верифікатор звітуватиме в окремий статус-файл без другого watchdog-контуру. |
| **7** | Топологія запису `stats/daily.json` (7Б-1) | Правило «один файл — один writer»: проміжні `partial/*.json` не створюються. О `00:03` єдиний власник [rollover.py](../src/core/rollover.py) обчислює фінальний `data/stats/daily.json` (за завершену добу `D-1`, `is_final: true`), `data/archive/stats/YYYY-MM-DD.json` і щопонеділка `data/stats/weekly.json` напряму з сирих архівів `data/archive/{emergency,planned,gpv}/(D-1).json` (нуль змін у `eventlist.py` та `gpv/engine.py`). |
| **8** | Незакриті події `ends_at: null` (8А) | Події без часу завершення («до відновлення») не входять у точні `*_hours`; вони обліковуються в окремому бакеті: `open_ended_events_count`, `estimated_open_ended_house_hours` (оцінка до `min(last_seen_at, day_end)`), `has_open_ended_events`. |
| **9** | Години ГПВ і DST (9А) | Офіційна метрика — «капсуло-години за графіком» (`1` символ `"0"` = `0.5` капсуло-години, `duration_semantics: "wall_clock_capsules_30m"`, узгоджено з [ADR-005](adr/0001-architecture-and-owner-decisions.md)), із обов'язковими тестами на 23- та 25-годинні доби (`2026-03-29`, `2026-10-25`). |
| **10** | Стани `canceled` і `waiting` ГПВ (10А) | При `waiting`/`stale`/`error` → `data_available: false`, години = `null` (не `0`). При `canceled` → `canceled: true`, `data_available: true`, зберігаються фактичні минулі `"0"`-капсули до часу скасування (за логікою [modes.py](../src/core/gpv/modes.py#L92-L101)). |
| **11** | Імена та глибина тижневих архівів (11Б + 11А) | Тижневі архіви зберігаються як `data/archive/stats/weekly/YYYY-Www.json` (напр. `2026-W49.json`) із додаванням `_parse_iso_week_stem()` у [rollover.py](../src/core/rollover.py). Глибина: 30 днів добових архівів, 12 тижнів тижневих; тижні старші за 30 днів **заморожуються** (`recompute_frozen: true`, не перераховуються автоматично). |
| **12** | Окремий контур `stats` (12Б) | Додається окремий контур **`stats`** у `status.schema.json`, [status.py](../src/core/status.py), [watchdog.py](../src/core/watchdog.py), [config.yaml](../config.yaml) та [panel.py](../src/core/panel.py), що контролює щоденне зведення о `00:03`. |
| **13** | Інструментарій та реєстр термінів (13А) | Очищення [terms.yaml](../terminology/terms.yaml) і розширення [term_lint.py](../tools/term_lint.py) входять до спільного підготовчого **Етапу 0**. |
| **14** | Мова коду та двомовність (14А) | Докстрінги в `src/` лишаються англійською (фіксуємо правило в [naming-rules.md](../terminology/naming-rules.md)); документація та тексти панелі/підсумків — українською. Повний двомовний контрактний шар (`summary_text: {uk, en}`, `docs/en` через `po4a`) — окрема майбутня ініціатива поза цим планом. |
| **15** | Формат документації плану | Єдиний детальний майстер-план `docs/17-modernization-plan.md` замість розрізнених чернеток. |

### 0.2. Рішення `ADR-009` (зафіксовано в Етапі 0.8)

Рішення `ADR-009` уже зафіксовано в [docs/adr/0001-architecture-and-owner-decisions.md](adr/0001-architecture-and-owner-decisions.md) (у ході хвилі W1 Етапу 0.8) із таким змістом:

> **ADR-009: Ізольований довідник «адреса → підчерга ГПВ» (`subqueues`) та похідна аналітика (`stats`)**
>
> **Рішення:**
> 1. Проєкт публікує окремий версіонований набір відкритих даних про відповідність житлових адрес Старокостянтинівської міської ТГ (`UA68040390000011141`) підчергам ГПВ (`subqueues/tree.json`, `subqueues/registry.json`, `subqueues/changes.json`). Єдине первинне джерело v1 — офіційний XLSX-файл АТ «Хмельницькобленерго» «Черги на відключення». Контур `subqueues-sync` працює ізольовано від зрізів `emergency`, `planned`, `gpv`; помилка чи блокування XLSX не впливають на інші набори.
> 2. Проєкт публікує похідний шар добової та тижневої аналітики відключень (`stats/daily.json`, `stats/weekly.json`), обчислений виключно поверх наявних зрізів та 30-денних архівів без жодних додаткових HTTP-запитів до `hoe.com.ua`.
>
> **Межі:**
> - До `subqueues` включаються лише житлові будинки, корпуси/блоки й квартири в межах 67 н.п. громади, що пройшли класифікацію й територіальну перевірку. Одна адреса може мати кілька підчерг.
> - Проєкт не домислює відсутні відповідності, не вгадує підчергу за близькістю, не зберігає персональні дані (лише адресні токени відкритого довідника обленерго) та супроводжує дані дисклеймером щодо первинності офіційного джерела.
> - Живий API-верифікатор (`subqueues-verify`) винесений у v2 і не входить до обсягу v1.
>
> **Умови запуску реалізації `subqueues`:** обов'язкове завершення Етапу 0A (офлайн-аудит дозволеного реального XLSX із перевіркою формату, атрибуції у [11-security-licensing-ethics.md](11-security-licensing-ethics.md) та [SOURCES.md](../SOURCES.md), мінімізації даних і калібруванням порогів `guards`).

### 0.3. Нормативні правки до чинних документів (закрито в Етапі 0.8 + синхронізація по ходу етапів)

1. **[01-charter-and-scope.md](01-charter-and-scope.md):**
   - У §5.1 (`IN`) додати: окремий ізольований довідник «житлова адреса → підчерга ГПВ» (з офіційного XLSX, лише для 67 н.п. громади) та похідну добову/тижневу статистику відключень (`stats/daily`, `stats/weekly`).
   - У §5.2 (`OUT`) замінити загальну заборону на точне розмежування: у зрізах `emergency`/`planned`/`gpv` адресний мапінг до підчерг, як і раніше, відсутній; вводиться заборона на домислювання підчерг, парсинг `.xls`/`.ods`/PDF, пошуковий веб-інтерфейс для мешканців і живий API-верифікатор у v1.
2. **[11-security-licensing-ethics.md](11-security-licensing-ethics.md) та [SOURCES.md](../SOURCES.md):** зафіксовано умови використання й атрибуцію XLSX-джерела `hoe.com.ua`, оцінку мінімізації адресного набору.
3. **[04-address-editorial-rules.md](04-address-editorial-rules.md), [05-gpv-specification.md](05-gpv-specification.md), [07-data-contracts.md](07-data-contracts.md), [08-scheduling-and-operations.md](08-scheduling-and-operations.md), [10-consumer-guide.md](10-consumer-guide.md), [14-terminology.md](14-terminology.md):** оновлюються синхронно зі схемами, правилами адрес та [terms.yaml](../terminology/terms.yaml).
4. **Окремий етап 0.8 — «Перегляд та внесення змін в основну документацію проєкту»:** виконано 2026-12-03 (хвилі W0–W5 за [19-core-docs-transformation.md](19-core-docs-transformation.md)).

---

## Частина I. Спільний підготовчий Етап 0 (фундамент і чистка технічного боргу)

Цей етап виконується **першим** перед реалізацією як `stats`, так і `subqueues`. Він усуває дублювання констант, фіксує підтверджений дефект профілю вулиць, готує лінтери та уніфікує [rollover.py](../src/core/rollover.py).

| № | Завдання | Точні файли й символи | Суть змін | Перевірка (DoD) |
|---|---|---|---|---|
| **0.1** | Єдине джерело `SUBQUEUE_IDS` та `ALL_LIGHT_GRID_48` | `src/core/constants.py` *(новий)*; [grammar.py](../src/core/gpv/grammar.py#L22); [rollover.py](../src/core/rollover.py#L23-L37); [panel.py](../src/core/panel.py#L15); [term_lint.py](../tools/term_lint.py#L30-L47); [terms.yaml](../terminology/terms.yaml) | Винести `SUBQUEUE_IDS` (`("1.1", ..., "6.2")`) і `ALL_LIGHT_GRID_48` (`"1" * 48`) в один модуль `src/core/constants.py`, у `grammar.py` та `rollover.py` лишити імпорт/реекспорт, оновити `panel.py` та перевести `_subqueue_ids_from_source()` у `term_lint.py` на `src/core/constants.py`. | Розбіжність між `constants.SUBQUEUE_IDS` і `terms.yaml` падає в `term_lint.py`. |
| **0.2** | Актуалізація `terms.yaml` і розширення `term_lint.py` | [terms.yaml](../terminology/terms.yaml); [terms.schema.json](../terminology/terms.schema.json); [term_lint.py](../tools/term_lint.py) | **Виконано в Етапі 0.8 (W2, 2026-12-03):** виправлено `term.gpv` (`code_refs`), додано `data_branch` до `terms.schema.json` та `term_lint.py` (перевірки `code_refs`, `data_paths`, `SUBQUEUE_IDS == enum.subqueue_id`, скан статус-літералів у `src/`). У п. 0.1 перевести `_subqueue_ids_from_source()` на `src/core/constants.py`. | `term_lint.py` зелений на чистому репо і падає при навмисному розсинхроні. |
| **0.3** | Зафіксувати правило мови докстрінгів і таблицю процесів | [naming-rules.md](../terminology/naming-rules.md) | Документально зафіксувати стандарт проєкту: Python-докстрінги модулів/класів/функцій у `src/` пишуться англійською; документація (`docs/`), назви в `terms.yaml` та інтерфейсні підписи — українською. Додати `subqueues-sync` і `stats` у §3.1. | `term_lint.py` і `check_links.py` зелені. |
| **0.4** | Чистка профілю й правил адрес за знахідками 0A | [community.py](../src/core/community.py#L12-L21); [build_profile.py](../tools/profile_builder/build_profile.py); [community-profile.json](../data/reference/community-profile.json#L204-L205); [address-rules.json](../data/reference/address-rules.json); [docs/04](04-address-editorial-rules.md) | 1) Додати префікси `алея` (`вул. алея Хохтіф` → `алея Хохтіф`, з `raw_variants: ["алея Хохтіф", "вул. алея Хохтіф"]`) і `урочище` до `_PREFIX_PATTERNS` і `build_profile.py`; прибрати авто-мапінг `бул.`/`б.` у `б-р` (бульварів у громаді немає). 2) Додати підтверджену власником **`вул. Красносільська`** до `с. Красносілка` (`UA68040390320027104`). 3) У `address-rules.json`: додати `rename` **`бул.Острозького`** і **`бул. Острозького`** → **`вул. Острозького`**. 4) Прибрати хвостову крапку у **`вул. Кріпосний вал.`** → **`вул. Кріпосний вал`** (зі збереженням старого написання в `raw_variants`). 5) **Варіант Б (рішення власника):** зберегти `с. Попівці \| урочище Новики` як житлову адресу (`type: "урочище"`, `name: "Новики"`, `full_name: "урочище Новики"`, `raw_variants: ["урочище Новики, №1", "урочищеНовики, №1", "вул. урочище Новики, №1"]`) **без** додавання `урочище` до `exclusions.json`; `м. Старокостянтинів \| вул. Новики` лишається окремою міською вулицею. | Тести у `test_community.py` і `test_normalize.py` зелені; `validate_schemas.py` зелений. |
| **0.5** | Гнучкі контрактні перевірки CI | [test_contracts.py](../tests/unit/test_contracts.py#L31-L79); [validate_schemas.py](../tools/validate_schemas.py#L68-L87) | Замінити крихку перевірку `assert len(schema_files) == 8` на перевірку множини обов'язкових файлів схем (`REQUIRED_SCHEMAS.issubset(...)`), щоб випадкове видалення схеми ловилося, а додавання нових схем не ламало CI заздалегідь. | `pytest tests/unit/test_contracts.py` зелений. |
| **0.6** | Уніфікація запису, retention і діагностики ядра | [rollover.py](../src/core/rollover.py#L205-L254); [manifest.py](../src/core/manifest.py#L38-L65) | 1) У `rollover.py` перевести записи вітрини з `atomic_write_json` на `write_json_if_changed` (окрім write-once сирих архівів). 2) Підготувати `prune_retention()` до керованого списку архівів + додати `_parse_iso_week_stem("YYYY-Www")`. 3) У `normalize_manifest_status()` виводити перелік дозволених статусів у `ValueError`, а в `build_manifest()` брати `payload.get("schema_version", "1.0")`. | Всі наявні тести `test_rollover.py`, `test_manifest.py` і `test_storage_status.py` зелені. |
| **0.7** | Підготовка `local-inspector` до багатосегментних архівів | [sources.py](../local-inspector/inspector/sources.py#L134-L139) | *(Відкладено в окремий Етап 6 після v1 за рішенням D3 `docs/18`, бо пакет має власний `.venv` і репозиторій поза CI/DoD.)* Розширити `_route_json_path` для підтримки 4-сегментних шляхів `archive/stats/weekly/YYYY-Www.json` і нових секцій (`subqueues`, `stats`). | Тести `local-inspector` зелені. |
| **0.8** | **Перегляд та внесення змін в основну документацію проєкту** | `docs/00..19`, [README.md](../README.md), [AGENTS.md](../AGENTS.md), `schemas/README.md`, [CONTRIBUTING.md](../CONTRIBUTING.md), [CHANGELOG.md](../CHANGELOG.md), [SOURCES.md](../SOURCES.md), [NOTICE](../NOTICE), [SECURITY.md](../SECURITY.md), [docs/adr/0001](adr/0001-architecture-and-owner-decisions.md) | Узгодити скоуп `subqueues`/`stats` у всіх чинних документах; синхронізувати контракти й терміни (16 схем, 7 контурів, `terms.yaml`/`docs/14`); описати операції (`exit`-коди, `ETag`, discovery, `fallback`); позначити історичні `docs/15/16`; **закласти двомовність** (uk — джерело, en — похідна, `po4a`, терміни uk/en). Повний план — [docs/19](19-core-docs-transformation.md) (W0–W5). | 0 суперечностей (`docs/13` §9.1); `check_links`/`term_lint`/`term_render --check`/`validate_schemas` зелені; DoD [docs/19 §11](19-core-docs-transformation.md#11-критерії-завершення-dod). |

> **Зауваження щодо меж enum-ів:** `SourceState` у [http.py](../src/core/http.py) (`ok`, `empty`, `blocked`, `layout_changed`, `http_error`) та enum статусів у [manifest.schema.json](../schemas/manifest.schema.json#L27) (`ok`, `waiting`, `stale`, `canceled`, `error`) **не розширюються**. Покриття статистики виражається полями `data_available` і `coverage`, а провал запобіжника `subqueues` — статусом контуру `error` + `details.guard_failed = true`.

---

## Частина II. Модуль `subqueues` (v1: XLSX-парсер адрес і підчерг; беклог v2)

### II.1. Мета, межі та передумови (Етап 0A — обов'язковий GO/NO-GO gate)

#### Мета і межі v1
- Зібрати, очистити й опублікувати у гілці `data` версіонований довідник «житлова адреса громади → підчерги ГПВ (`1.1`..`6.2`)» разом з історією змін підчерг (`changes.json`).
- **Не входить до v1:** пошуковий API/веб-інтерфейс для мешканців, парсинг `.xls`/`.ods`/PDF, зміна існуючих парсерів `emergency`/`planned`/`gpv`, а також нічний API-верифікатор (`subqueues-verify` — винесено в беклог v2).

#### Результати Етапу 0A (ПРОЙДЕНО — GO, 2026-12-02)
Локальний офлайн-аудит реального файла в `tmp/subqueues_audit/` (ігнорується в [.gitignore](../.gitignore)) успішно виконано до початку коду:
- **Аудитований файл:** `Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx` (довідково поруч у папці є PDF `1 838 310` байт, поза скоупом парсера).
- **Метадані контейнера:** розмір `183 731` байт (`179.4 КБ`), `sha256`: `3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf`, `12` записів у ZIP, `1 234 394` байт (`1.18 МБ`) у розпакованому вигляді.
- **Структура аркуша:** єдиний аркуш `'Аркуш1'` (`worksheets/sheet1.xml`), `3 610` рядків (`row 1` = `'Старокостянтинівський РЕМ'`, `row 2` = порожній, `row 3` = шапка `'Населений пункт' | 'Вулиця' | 'Список будинків' | 'Черга/підчерга'`, `rows 4..3610` = `3 607` рядків даних).
- **Типи клітинок:** `t="s"` (`14 132`), **числові клітинки без `t="s"` (`308`, з них `301` зі значенням у колонці C — одиночні номери будинків, `7` — порожні плейсхолдери)**, `missing_r = 0`, порожніх клітинок у даних `A=0, B=0, C=0, D=0`. Колонка `D` строго має вигляд `'<X.Y>. підчерга'` для всіх 12 підчерг.
- **Знахідка приватності (`docProps/core.xml`):** поле `<cp:lastModifiedBy>` містить ПІБ працівника обленерго — додаткове підтвердження правила **5А** (сирий XLSX ніколи не комітити в git).

| Перевірена метрика | Одиниця виміру | Підтверджений факт (XLSX 23.11.2026) |
|---|---|---|
| Рядків даних у XLSX РЕМ №12 | рядки таблиці (`r >= 4`) | **`3 607`** |
| Рядків громади / чужих н.п. | рядки таблиці | **`860`** / **`2 747`** (`283` чужих н.п.) |
| Покриття н.п. громади | КАТОТТГ | **`67 / 67` (100 %)** |
| Унікальних `(н.п., сира вулиця)` у XLSX | пари | **`750`**: `701` exact (у т.ч. **`699`** канонічних вулиць через 2 rename-колізії), `18` excluded-пар (`19` рядків), `31` `unverified_street` (з них `27` — у 4 селах-тезках); `ambiguous_range` серед **вулиць** не зафіксовано |
| Сирих будинкових токенів (`810` exact-рядків) | токени через кому/крапку з комою | **`14 739`** токенів; унікальних адрес — **≈`14 508`–`14 634`** (`14 371` не відтворюється без неописаної канонікалізації; точне правило фіксується в контракті) |
| Мультипідчергових адрес (`len > 1`) | адресні токени | **`96`** у базових класах (напр. `вул. Авіаторів, 28` → `['2.1', '2.2', '4.1']`) |

> **Вердикт Етапу 0A: GO для `subqueues` v1.** Структура XLSX чиста, всі 67 н.п. покриті, пороги `guards` підтверджено, усі крайові формати токенів і вулиць зафіксовано нижче. Подальші локальні аудити проводяться за процедурою скіла `.agents/skills/subqueues-xlsx-audit/SKILL.md` (перед релізом v1 і подієво при `layout_changed` або `guard_failed`).

### II.2. Контракти даних першими (Draft 2020-12) та структура файлів

Усі шість JSON-файлів `subqueues` описуються схемами Draft 2020-12 (`subqueue-tree.schema.json`, `subqueue-registry.schema.json`, `subqueue-changes.schema.json`, `subqueue-state.schema.json`, `subqueue-review.schema.json`, `subqueue-excluded.schema.json`) до написання парсера і реєструються у [terms.yaml](../terminology/terms.yaml), [07-data-contracts.md](07-data-contracts.md), [14-terminology.md](14-terminology.md) та [validate_schemas.py](../tools/validate_schemas.py).

#### 1) `schemas/subqueue-tree.schema.json` → `data/subqueues/tree.json`
- Легка вітрина для споживача `SvitloSk` (реєструється в `SHOWCASE_DATASETS` → `data/manifest.json`).
- Обов'язкові поля кореня: `schema_version` (`"1.0"`), `status` (`"ok"`), `community_id`, `reference_version` (`YYYY-MM-DD`), `source_sha256`, `generated_at`, `counts`, `administrative_center`, `starostynski_okruhy`.
- **Заборона щоденного шуму:** не містить `age_days` або `verified_at`. При повторному прогоні на незмінному XLSX і правилах файл не перезаписується, `sha256` у маніфесті не змінюється.

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "reference_version": "2026-11-23",
  "source_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "counts": { "settlements": 67, "streets": 699, "addresses": 14508 },
  "administrative_center": {
    "settlement_id": "UA68040390010084208",
    "settlement": "м. Старокостянтинів",
    "streets": {
      "вул. Авіаторів": {
        "street_id": "st-a1b2c3d4",
        "aliases": [],
        "houses": {
          "28": ["2.1", "2.2", "4.1"],
          "28 кв.2": ["2.1"],
          "28 блок 62": ["2.1"]
        }
      }
    }
  },
  "starostynski_okruhy": [
    {
      "okruh_id": "okr-babine",
      "settlements": [
        {
          "settlement_id": "UA68040390030011223",
          "settlement": "с. Бабине",
          "streets": {
            "вул. Івана Богуна": {
              "street_id": "st-e5f60718",
              "aliases": [],
              "houses": { "10": ["1.1"] }
            }
          }
        }
      ]
    }
  ]
}
```

#### 2) `schemas/subqueue-registry.schema.json` → `data/subqueues/registry.json`
- Повна канонічна база адрес громади (реєструється в `SHOWCASE_DATASETS` → `data/manifest.json`).
- Обов'язкові поля кореня: `schema_version`, `status` (`"ok"`), `community_id`, `reference_version`, `source_sha256`, `generated_at`, `source` (`url`, `filename`, `reference_version`), `counts`, `items[]`.
- Поля кожного запису в `items[]`:
  - `address_key` — унікальний первинний ключ `(settlement_id, street_id, house_key)`;
  - `settlement_id`, `settlement`;
  - `street_id` — **імутабельний** сурогатний ID (`st-<8 hex>` або `st-<12 hex>` при ескалації колізії), призначений при першій появі вулиці;
  - `id_derivation` — `{ "settlement_id": "...", "key_at_creation": "..." }` (аудит первинного ключа);
  - `canonical_street`, `aliases[]` — актуальна назва та список попередніх назв після перейменувань;
  - `street_match` — enum: `"exact"` | `"new_in_xlsx"` | `"missing_in_profile"`;
  - `house_key` (нормалізований для відображення, напр. `"2 блок 4"`), `raw_house` (оригінальний токен РЕМ, напр. `"2 б.4"`), `base_house` (`"2"`), `kind` (`"house"` | `"house_frac"` | `"block"` | `"entrance"` | `"apartment"`);
  - `subqueues[]` (відсортований унікальний масив зі значень `"1.1"`..`"6.2"`), `source_rows[]`.

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "reference_version": "2026-11-23",
  "source_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "source": {
    "url": "https://hoe.com.ua/Content/Uploads/GPV6/xls/...",
    "filename": "Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx",
    "reference_version": "2026-11-23"
  },
  "counts": { "addresses": 14508, "multi_subqueue": 96 },
  "items": [
    {
      "address_key": "UA68040390010084208|st-a1b2c3d4|2 блок 4",
      "settlement_id": "UA68040390010084208",
      "settlement": "м. Старокостянтинів",
      "street_id": "st-a1b2c3d4",
      "id_derivation": { "settlement_id": "UA68040390010084208", "key_at_creation": "вул. Ессенська" },
      "canonical_street": "вул. Ессенська",
      "aliases": [],
      "street_match": "exact",
      "house_key": "2 блок 4",
      "raw_house": "2 б.4",
      "base_house": "2",
      "kind": "block",
      "subqueues": ["3.2"],
      "source_rows": [1770]
    }
  ]
}
```

#### 3) `schemas/subqueue-changes.schema.json` → `data/subqueues/changes.json`
- Окремий журнал реальних змін підчерг та житлового фонду (реєструється в `SHOWCASE_DATASETS` → `data/manifest.json`).
- Обов'язкові поля кореня: `schema_version`, `status` (`"ok"`), `community_id`, `generated_at`, `latest_reference_version`, `retention_policy` (`window_days: 30`, `pinned_latest_batch_if_stale: true`), `summary` (`total_events`, `subqueue_changed`, `added`, `removed`, `street_renamed`, `mass_changes[]`), `items[]`.
- Дозволені `change_type`: `"subqueue_changed"`, `"added"`, `"removed"`. (Перейменування вулиці фіксується в `summary.street_renamed` / `state.json`, але **не** створює фальшивих `"added"`/`"removed"`).

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "latest_reference_version": "2026-12-01",
  "retention_policy": { "window_days": 30, "pinned_latest_batch_if_stale": true },
  "summary": {
    "total_events": 2,
    "subqueue_changed": 1,
    "added": 1,
    "removed": 0,
    "street_renamed": 0,
    "mass_changes": []
  },
  "items": [
    {
      "change_id": "chg-20261201-sta1b2c3d4-15",
      "detected_at": "2026-12-01T14:48:05+02:00",
      "reference_version": "2026-12-01",
      "previous_reference_version": "2026-11-23",
      "change_type": "subqueue_changed",
      "settlement_id": "UA68040390010084208",
      "settlement": "м. Старокостянтинів",
      "street_id": "st-a1b2c3d4",
      "street": "вул. Миру",
      "house": "15",
      "old_subqueues": ["5.1"],
      "new_subqueues": ["4.2"]
    }
  ]
}
```

#### 4) `schemas/subqueue-state.schema.json` → `data/subqueues/state.json`
- Службовий стан модуля (живе у гілці `data`, **не** реєструється в `manifest.json`; єдиний writer — `run_subqueues_sync`).
- Містить лише те, що не можна або небезпечно виводити з вітрини:
  - `schema_version`, `updated_at`, `last_xlsx_sha256`, `last_reference_version`, `etag`, `last_modified`;
  - `street_registry`: словник виданих `street_id` → `{settlement_id, key_at_creation, current_key, aliases[], created_at}` (гарантує, що ID ніколи не перепризначається й не перевикористовується);
  - `missing_houses`: `{address_key: {"miss_count": 1, "first_missing_at": "...", "last_payload": {...}}}` (для 2-прогінного анти-шуму зникнення: `miss_count == 1` утримує запис активним зі збереженням ID, `miss_count >= 2` переводить у `removed` і видаляє з вітрини; при поверненні до вичерпання ліміту ID повністю відновлюється);
  - `renamed_streets[]`: аудит-лог виявлених перейменувань.

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-02T14:48:05+02:00",
  "last_xlsx_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "last_reference_version": "2026-11-23",
  "etag": null,
  "last_modified": null,
  "street_registry": {
    "st-a1b2c3d4": {
      "settlement_id": "UA68040390010084208",
      "key_at_creation": "вул. Ессенська",
      "current_key": "вул. Ессенська",
      "aliases": [],
      "created_at": "2026-12-02T14:48:05+02:00"
    }
  },
  "missing_houses": {
    "UA68040390010084208|st-a1b2c3d4|99": {
      "miss_count": 1,
      "first_missing_at": "2026-12-02T14:48:05+02:00",
      "last_payload": { "house_key": "99", "raw_house": "99", "kind": "house", "subqueues": ["3.2"] }
    }
  },
  "renamed_streets": []
}
```

#### 5) Статусні й службові звіти у `data/status/` (поза `manifest.json`)
- **`data/status/subqueues-sync.json`:** валідується стандартною [status.schema.json](../schemas/status.schema.json) (`contour: "subqueues-sync"`). У полі `details` фіксує: `reference_version`, `age_days`, `xlsx_sha256`, `addresses_total`, `streets_total`, `new_streets_count`, `ambiguous_deferred_count`, `guard_failed: bool`, `failed_guards: []`, `guards_summary: {}`.
- **`schemas/subqueue-review.schema.json` → `data/status/subqueues-review.json`:** нерозв'язані аномалії (невідомі вулиці в `ambiguous_in_rem`, підозрілі/некласифіковані токени будинків, зокрема `a/b/c`, `45-9`, `47 (1)`, `8 масив 8`) із `reason`, `settlement_id`, `raw_street`, `sample_houses`, `fix_template`.
- **`schemas/subqueue-excluded.schema.json` → `data/status/subqueues-excluded.json`:** прозорий журнал автоматично відсіяних об'єктів (`garage`, `box`, `premises`, `pole`, `road_km`, техпримітки) із `first_seen_at`, `last_seen_at`, `count`.

### II.3. Безпечний OOXML-читач (`src/core/subqueues/xlsx.py`)

Згідно з інваріантом мінімального runtime (`openpyxl` заборонено), читач реалізується виключно на stdlib `zipfile` + наявному `lxml.etree`:
1. **Перевірка контейнера й формату:** приймається лише `.xlsx` (ZIP із OOXML-структурою). Якщо прийшов HTML (наприклад, сторінка помилки або WAF) або `.xls`/`.ods` — читач негайно повертає помилку формату, яка в рунері мапиться в `source_state = "layout_changed"` (без зміни вітрин).
2. **Захист від zip-bomb та XXE:**
   - ліміт стисненого файла: `<= 8 МБ` (`8 * 1024 * 1024` байт);
   - ліміт сумарного розпакованого розміру читаних XML-записів: `<= 40 МБ` (перевірка за `ZipInfo.file_size` + потоковий лічильник читання);
   - ліміт кількості записів у ZIP: `<= 500`;
   - XML-парсер `lxml.etree.XMLParser(resolve_entities=False, no_network=True, dtd_validation=False, huge_tree=False)`.
3. **Коректний розбір OOXML:**
   - читання `xl/workbook.xml` → `xl/_rels/workbook.xml.rels` → знаходження цільового аркуша (`xl/worksheets/sheet*.xml`) та `xl/sharedStrings.xml`;
   - підтримка типів клітинок: `t="s"` (індекс у `sharedStrings`), `t="inlineStr"` (`<is><t>`), `t="str"` та числових клітинок без `t="s"` (у реальному XLSX **308** таких клітинок: **301** зі значенням у колонці C — одиночні номери будинків на зразок `1`, `10`, `22`, і **7** порожніх плейсхолдерів, які читач має ігнорувати), а також перевірка формату колонки `D` (`'<X.Y>. підчерга'`);
   - **обов'язковий розбір атрибута `r` (напр. `C14`) для sparse cells:** порожні клітинки в XLSX можуть бути опущені в XML; опора лише на порядок `<c>` без `r` зсуває колонки і прив'язує підчергу до чужої адреси. При відсутності `r` рядок вважається пошкодженим (`layout_changed`).

### II.4. Модель ідентичності `street_id`, три виміри якості та фільтрація

1. **Імутабельний `street_id` (виправлено дефект хешування поточної назви):**
   - Початковий кандидат для **нової** вулиці: `"st-" + sha256(f"{settlement_id}|{canonical_street_key}".encode("utf-8")).hexdigest()[:8]`.
   - **Детекція колізій:** перед призначенням перевіряється, чи не зайнятий вже цей `street_id` іншою парою `(settlement_id, key_at_creation)` у `state.json`. Якщо зайнятий — алгоритм розширює digest до `[:12]` (`st-<12 hex>`), а якщо колізія лишається — зупиняє публікацію (`error`, без пошкодження вітрин).
   - **Заборона зміни/перевикористання:** призначений `street_id` зберігається у `state.json` назавжди; він **ніколи не переобчислюється** при зміні `canonical_street_key` і ніколи не передається іншій вулиці.
   - **Автодетектор перейменування вулиць (`street_renamed`):** якщо в межах одного `settlement_id` за прогін одна вулиця зникла, інша з'явилась і має `>= 80 %` спільних `house_key` з ідентичними `subqueues` (та принаймні мінімальний поріг, напр. `>= 3` будинки, щоб не зливати дрібні однобудинкові провулки), запис у `state.json` зберігає старий `street_id`, оновлює `current_key`, додає стару назву в `aliases[]` і не генерує фальшивих `added`/`removed` у `changes.json`.

2. **Три незалежні виміри якості (`Base + Overlay`):**
   - *Шар `Base` (`main/data/reference/`):* [community-profile.json](../data/reference/community-profile.json), [address-rules.json](../data/reference/address-rules.json), [exclusions.json](../data/reference/exclusions.json).
   - *Шар `Overlay` (`main/data/reference/subqueues_rules/` — лише в гілці `main`, не копіюється в гілку `data` кроком `cp -f data/reference/*.json` у `daily-rollover.yml`):* `settlement-overlay.json` (67 н.п., прапорці `ambiguous_in_rem: true` для **4 підтверджених сіл-тезок**: `с. Залісся` (`UA68040390250049887`, 1 вулиця в профілі / 18 чужих у XLSX), `с. Писарівка` (`UA68040390510029429`, 9 / 4), `с. Решнівка` (`UA68040390580063555`, 9 / 3), `с. Дубина` (`UA68040390210094737`, 2 / 2)) та `house-rules.json` (правила класифікатора будинків).
   - **Вимір А — Територіальне зіставлення поселення:** точний матчинг до 67 КАТОТТГ. Чужі н.п. (283 н.п. / 2 747 рядків) відкидаються на вході. Якщо відсутнє хоча б 1 із 67 н.п. громади — провал `settlements_coverage`.
   - **Вимір Б — Зіставлення вулиці (рішення 4А + знахідки 0A):**
     - є в профілі/аліасах (включно з `вул. Красносільська` у с. Красносілка та виправленими `бул.Острозького` → `вул. Острозького`, `вул. Кріпосний вал.` → `вул. Кріпосний вал`) → `street_match: "exact"`;
     - немає в профілі, але село **не** має `ambiguous_in_rem: true` (наприклад, неоднозначний `пров. Польовий` буд. `1` у м. Старокостянтинів поруч із `пров. 1..29 Польовий`) → публікується з `street_match: "new_in_xlsx"` + запис у `subqueues-review.json` без сліпого злиття з `1 Польовим`;
     - немає в профілі і село має `ambiguous_in_rem: true` (`Залісся`, `Писарівка`, `Решнівка`, `Дубина`) → **не публікується**, відкладається у `subqueues-review.json` (ризик чужого села-тезки).
   - **Вимір В — Класифікатор будинкових токенів (`src/core/houses.py`) на базі 100 % перевірених токенів XLSX:**
     - **5 чистих житлових класів (`clean`, без схлопування):**
       1. `house` (`"28"`, `"12А"`, дефіс/слеш перед літерою: `"12-а"` → `"12А"`, `"20/а"` → `"20А"`);
       2. `house_frac` (`"28/1"`, зворотний слеш `\` → `/`: `"5\4"` → `"5/4"`, `"34\1"` → `"34/1"`, дріб із літерою `"2/12-А"` → `"2/12А"`);
       3. `block` (`"28 блок 62"`, `"2 б.4"` → `"2 блок 4"` зі збереженням `raw_house`, злиті й безкрапкові форми `"35 б1"`, `"45бл17"`, `"15 б 1"`, `"22 Б5"`, `"1/137 б 2"`, `"32блок 5"`, літерні блоки `"8 блок"`, `"8 блок А"`, `"8 блокА"`, `"8 блок Бб"`, `"8 блок В"`, `"8 блокВ"`, а також дужкові секції житлово-комерційного комплексу `вул. Ессенська, 31 (1)..31 (5)` — окремо від `31`);
       4. **`entrance` (окремий підтип за рішенням власника)** — під'їзди (`"5/6 під.1"`, `"5/6 під.2"` на `вул. Героїв Небесної Сотні`, суворо окремо від `підв.`/`підвал`);
       5. `apartment` (`"28 кв.2"`, включно зі злитим `"37кв 14"` → `"37 кв.14"` — **суворо квартири**).
     - **`excluded` (у `subqueues-excluded.json`):** `pole` (`"оп.54"`), `road_km` (`"12 км"`, `"132 км.+22"`), `garage` (`"45 гар."` і злиті `"4гараж"`, `"20/6гараж"`, `"11гар"`, `"14гар"`), `box` (`"28 бокс 2"`), `premises` (`"3 пр.1"`, `"прим."`, `"підв."` / `"підвал"` — нежитлові приміщення), нежитлові/технічні дужки й мітки (`"1 (костел)"`, `"5 дача"` у с. Губча, `"(бойлерна)"`, `"кіоск"`, `"магазин"`).
     - **`review` (у `subqueues-review.json`, без домислювання):** токени з подвійним слешем `a/b/c` (наприклад, підтверджена одруківка `"1/1/144"` на `вул. Миру` поруч із реальним `"1/144"`), `"47 (1)"` (`вул. Захисників України` — територія лікарні/ЦПМСД), `"8 масив 8"` (`вул. Героїв Крут` — територія масиву біля в/ч), діапазон `"45-9"` (`вул. Грушевського` — імовірна одруківка від `45/9`, не розгортати автоматично), очевидні одруківки `"б"` (`с. Березне`) та `"46-"` (`с. Самчики`).

### II.5. Топологія записів, `changes.json` та інтеграція з `rollover.py`

1. **Послідовність одного прогону `run_subqueues_sync` (єдиний writer файлів `subqueues`):**
   `ensure_rollover()` → `fetch XLSX` (або `--local-xlsx <path>`) → `parse OOXML (xlsx.py)` → `pure build + diff (engine.py)` → `evaluate guards (guards.py)`:
   - **Захист від 403/WAF на рівні клієнта та CLI:** `src/core/subqueues/fetch.py` обов'язково кодує кириличний шлях XLSX через `urllib.parse.quote` (percent-encoding, із збереженням `/`) і передає `Referer: https://hoe.com.ua/page/pogodinni-vidkljuchennja` разом з ідентифікаційним `User-Agent`. У `src/runners/run_subqueues_sync.py` передбачено прапорець `--local-xlsx <path>`, який проганяє повний конвеєр `parse → build → guards → write` без мережевого GET (для локальної прийомки та ручного fallback при стійкому HTTP 403/WAF на GitHub Actions).
   - якщо `source_state` ∈ `{blocked, layout_changed, empty}` → вітрини `tree.json`, `registry.json`, `changes.json` і `state.json` **не змінюються**; оновлюється лише `data/status/subqueues-sync.json` (`status="error"`, `data_changed=false`, exit `1`); при `source_state == "http_error"` — аналогічно без змін вітрин, але `status="degraded"`, exit `1`;
   - якщо `xlsx_sha256 == state.last_xlsx_sha256` і хеш правил `Base + Overlay` не змінився → вітрини й `changes.json` **не змінюються**; оновлюється лише `data/status/subqueues-sync.json` (`status="ok"`, `source_state="ok"`, `data_changed=false`, `details.age_days`), exit `10`;
   - якщо будь-який `guard` провалений (без `--accept-mass-change`) → вітрини й `state.json` **не змінюються**; у `data/status/subqueues-sync.json` записується `status="error"`, `source_state="ok"`, `data_changed=false`, `details.guard_failed=true`, `details.failed_guards=[...]` (із fuzzy-підказками для зниклого н.п. та інструкцією `--accept-mass-change`), exit `2`;
   - якщо все успішно → атомарно через `write_json_if_changed`:
     1. `data/subqueues/tree.json`
     2. `data/subqueues/registry.json`
     3. `data/subqueues/changes.json`
     4. `data/subqueues/state.json`
     5. архівний зліпок `data/archive/subqueues/<YYYY-MM-DD>_<sha8>.json.gz` (однозначно стиснутий gzip через `write_gzip_json`, щоб не роздувати гілку `data` на десятки МБ)
     6. `data/status/subqueues-review.json` і `data/status/subqueues-excluded.json`
     7. `refresh_manifest(data_dir, now)` (лише якщо змінився хоча б один showcase-файл: `tree`, `registry`, `changes`)
     8. `update_contour_status(data_dir, "subqueues-sync", ..., record_telemetry=True)`
     9. exit `0`.

2. **Єдиний власник обрізання `changes.json` та `archive/subqueues/` — `run_daily_rollover`:**
   - Щодня о `00:03` (або при catch-up після пропущених діб) `run_daily_rollover` виконує функцію `prune_subqueues_history(data_dir, target_date, window_days=30)`:
     - видаляє з `changes.json` події, старіші за `30` календарних днів від `target_date`, **окрім** подій із `reference_version == latest_reference_version` (правило pinning: якщо обленерго не оновлювало XLSX понад 30 днів, остання хвиля змін утримується у `changes.json` до виходу нового файлу);
     - при зміні `changes.json` внаслідок обрізання оновлює `refresh_manifest()` у цьому ж циклі rollover;
     - очищує `data/archive/subqueues/*.json.gz` старше 30 днів (парсячи дату `<YYYY-MM-DD>` з префікса імені перед `_`), завжди залишаючи мінімум 2 останні версії (поточну та попередню базову для diff).

### II.6. Інваріанти та запобіжники (`src/core/guards.py`)

Перелік обов'язкових машинних перевірок перед записом вітрин (точні пороги фіналізуються після Етапу 0A):
1. `unique_address_keys`: `len(addresses) == len({a.address_key for a in addresses})` (0 дублів ключів).
2. `valid_subqueue_ids`: усі підчерги кожного запису належать `SUBQUEUE_IDS` і непорожні.
3. `settlements_coverage`: присутні всі `67 / 67` н.п. громади (`100 %`).
4. `min_addresses_ratio_vs_prev`: при наявності попередньої версії кількість активних житлових адрес `>= 0.90` від попередньої.
5. `max_vanished_streets_ratio`: частка зниклих вулиць `<= 0.01`.
6. `max_churn_ratio`: `(subqueue_changed + added + missing + removed) / prev_total <= 0.30` (знімається лише явним прапорцем `--accept-mass-change` після перевірки людиною).
7. `max_review_ratio`: частка некласифікованих/відкладених записів `<= 0.05`.

### II.7. Матриця відмов `subqueues`

> **Важливий інваріант [watchdog.py](../src/core/watchdog.py#L356) та [status.py](../src/core/status.py#L103-L108):** будь-який статус контуру, відмінний від `"ok"` (включно з `"attention"`), інкрементує `consecutive_failures` і змушує `watchdog` тримати відкритим GitHub Issue. Тому штатні відсіювання або відкладені вулиці в 4 селах-тезках (`ambiguous_in_rem`) повинні мати `status: "ok"`, а `"attention"` / `"error"` застосовуються виключно для реальних аномалій та збоїв.

| Ситуація збою | `tree` / `registry` / `changes` / `state` | `subqueues-sync.json` (`status` / `source_state`) | Exit code | Реакція `watchdog` / панелі |
|---|---|---|---|---|
| HTTP 403 / WAF / Turnstile | **Не змінюються** | `error` / `blocked` | `1` | Issue по контуру `subqueues-sync` при досягненні порогу (fallback: `--local-xlsx`) |
| HTTP 5xx / timeout / DNS | **Не змінюються** | `degraded` / `http_error` | `1` | Issue по контуру `subqueues-sync` при `consecutive_failures >= 3` |
| HTML-замість-XLSX / `.xls` / битий ZIP / zip-bomb / без `r` | **Не змінюються** | `error` / `layout_changed` | `1` | Issue «зміна структури XLSX» |
| Порожній або безрядковий аркуш | **Не змінюються** | `error` / `empty` (або `layout_changed`) | `1` | Issue по контуру |
| Зник н.п. / масовий churn > порогу | **Не змінюються** | `error` / `ok` (`details.guard_failed=true`) | `2` | Негайний GitHub Issue з fuzzy-підказкою та `--accept-mass-change` |
| Дубль `address_key` або колізія `street_id` (> 12 hex) | **Не змінюються** | `error` / `ok` (`details.guard_failed=true`) | `2` | GitHub Issue, зупинка публікації |
| Мультипідчергова адреса (`2.1, 2.2, 4.1`) | Публікується штатно масивом | `ok` / `ok` | `0` | Відображається коректно |
| Нова вулиця: однозначне село | Публікується з `new_in_xlsx` | `ok` / `ok` (`details.new_streets_count`) | `0` | Запис у `subqueues-review.json` + блок уваги панелі (без хибного Issue) |
| Нова вулиця: село-тезка (`ambiguous_in_rem`) | **Не публікується** у вітрини | `ok` / `ok` (`details.ambiguous_deferred_count`) | `0` | Відкладено у `subqueues-review.json` + лічильник на панелі (без вічного Issue) |
| Пошкоджений або відсутній `state.json` | Спроба відновлення з поточного `registry.json`; при неможливості — зупинка без перезапису вітрин | `error` / `ok` | `2` | Issue на ручну перевірку |
| XLSX і правила не змінилися | **Не змінюються** (той самий `sha256`) | `ok` / `ok` (`data_changed=false`) | `10` | Оновлюється лише `age_days` у статусі |

### II.8. Бюджет запитів і сітка cron (UTC та `Europe/Kyiv`)

- **Бюджет запитів `subqueues-sync`:** максимум **2** легкі GET-запити за запуск (сторінка ГПВ для пошуку актуального посилання + скачування XLSX за зміненого/невідомого URL або `ETag`/`Last-Modified`; для кириличного шляху виконується percent-encoding та передається `Referer: https://hoe.com.ua/page/pogodinni-vidkljuchennja`), `timeout_seconds: 30`, `retries: 3`, повага до `Retry-After`. Без пагінації (`max_pages: 50` стосується лише HTML-таблиці `/shutdown/eventlist`). При використанні `--local-xlsx` мережевих запитів 0 (workflow `subqueues-sync.yml` підтримує `workflow_dispatch` із можливістю передачі/вибору режиму).
- **Матриця розкладу (доведення відсутності колізій):**

| Workflow | Графік (`Europe/Kyiv`, зима UTC+2 / літо UTC+3) | Резервний GitHub `cron` (UTC) | `concurrency.group` |
|---|---|---|---|
| `daily-rollover.yml` | `00:03` щодня | `5 21,22 * * *` | `data-branch` (`cancel-in-progress: false`) |
| `emergency.yml` | `01:00`, `04:00`, `06:15–23:45` (:15/:45) | `15,45 4-20 * * *`, `0 23,2 * * *` | `data-branch` |
| `gpv-today.yml` | `01:05`, `06:05–23:35` (:05/:35) | `5,35 4-20 * * *`, `5 23 * * *` | `data-branch` |
| `gpv-tomorrow.yml` | `18:00–23:45` (:00/:15/:30/:45) | `0,30 16-17 * * *`, `0,15,30,45 18-21 * * *` | `data-branch` |
| `planned.yml` | `06:20`, `11:20`, `16:20`, `21:20` | `20 4,9,14,19 * * *` | `data-branch` |
| `watchdog.yml` | щогодини о `:20` | `20 * * * *` | `watchdog` |
| **`subqueues-sync.yml` (новий)** | **`05:48` і `14:48`** | `48 3,12 * * *` *(або 1–2 слоти з урахуванням DST)* | **`data-branch` (`cancel-in-progress: false`)** |

> Хвилина `:48` вільна до `18:00` на всьому добовому розкладі, не перетинається з жодним існуючим слотом, а спільна `concurrency.group: data-branch` серіалізує запис у гілку `data` навіть при зміщенні GitHub `schedule` на DST чи затримці черги. Логіка рунера залежить виключно від інжектованого `Clock` ([clock.py](../src/core/clock.py)), а не від UTC-години запуску.

- **Обробка `exit`-кодів у `subqueues-sync.yml`:** GitHub Actions вважає ненульовий код провалом кроку, тому workflow перехоплює код (`set +e`), **завжди** комітить `data/status/*` (і дані, якщо є), після чого `0|10` → success, `1|2` → `exit 1` (щоб `watchdog` спрацював). `exit 10` — не помилка, а «без змін».
- **Discovery і кеш джерела:** посилання на XLSX щоразу знаходиться на `/page/pogodinni-vidkljuchennja` (старі файли → 404; `GPV6` не хардкодити); `robots.txt` 404 трактується як «правил немає»; `ETag`/`Last-Modified` зберігаються в `state.json`, `304` = «без змін»; `sha256` лишається остаточним критерієм.

### II.9. Матриця тестів, міграція, відкат і беклог v2

- **Тести `subqueues`:**
  - *OOXML-читач:* синтетичний `.xlsx` (через `zipfile + lxml` у фікстурі): `sharedStrings`, `inlineStr`, sparse cells з пропущеними колонками (`A1`, `D1`), `.xls`/HTML → `layout_changed`, zip-bomb (> 8 МБ стиснених / > 40 МБ розпакованих / > 500 записів), XXE.
  - *Класифікатор `houses.py`:* ≥ 45 параметризованих тестів (усі 5 житлових класів `house`, `house_frac`, `block`, `entrance`, `apartment`: `28`, `28/1`, `5\4`, `28 кв.2`, `37кв 14`, `28 блок 62`, `5/6 під.1`, `31 (1)..31 (5)`, `35 б1`, `45бл17`, `8 блок А`, уніфікація `2 б.4`/`2 бл.2`/`2 блок 3` із збереженням `raw_house`; відсіювання `45 гар.`, `4гараж`, `20/6гараж`, `28 бокс 2`, `3 пр.1`, `прим.`, `підв.`/`підвал`, `1 (костел)`, `5 дача`, `оп.54`, `12 км`; направлення в `review` `1/1/144`, `47 (1)`, `8 масив 8`, `45-9`, `б`, `46-`; виправлення `алея Хохтіф` і `бул.Острозького` → `вул. Острозького`).
  - *Ідемпотентність та ідентичність:* повторний прогін на тому самому XLSX у інший день → exit `10`, 0 змін у `tree.json`/`registry.json`, незмінний `sha256`; перейменування вулиці (≥ 80 % збігу) → той самий `street_id`, 0 фальшивих `added`/`removed`; примусова колізія `st-<8 hex>` → ескалація до 12 hex або зупинка.
  - *Анти-шум та `changes.json`:* зникнення на 1 прогоні (`miss_count=1`, запис живий) → зникнення на 2 прогоні (`removed` у `changes.json`) → повернення (відновлення ID); обрізання в `rollover` (> 30 днів видаляються, остання хвиля притримується).
  - *Запобіжники:* випадання 1 н.п. або churn > 30 % → exit `2`, вітрини незмінні, `watchdog` формує Issue; `--accept-mass-change` → успішне оновлення.
- **Міграція та відкат:**
  - Перший запуск створює `tree.json`, `registry.json`, `changes.json` (із порожнім початковим дифом `items: []`), `state.json` та `status/subqueues-sync.json`.
  - При пошкодженні `state.json` — окрема безпечна процедура відновлення (`bootstrap_state_from_registry`) з чинного `registry.json` у гілці `data`.
  - При несумісній зміні `schema_version` (`1.0` → `2.0`) — перенесення попередніх даних у `archive/subqueues/v1/` до запису нової схеми.
- **Беклог v2 (`subqueues-verify` — поза обсягом v1):**
  - Окремий spike живих endpoint-ів (`GET /settlements`, `GET /streets/{id}`, `GET /houses/{id}`, `POST /shutdown-queues`), перевірка `robots.txt` і квот (≤ 150–180 запитів, пауза ≥ 1 с), публікація звіту лише в `data/status/subqueues-verification.json` без автозаміни даних XLSX.

---

## Частина III. Модуль `stats` (добова та тижнева аналітика відключень)

### III.1. Принцип, життєвий цикл і топологія записів (рішення 7Б-1 + 12Б)

1. **Нуль нових HTTP-запитів і нуль нових зовнішніх кронів.**
2. **Єдиний writer усього дерева `data/stats/` — `run_daily_rollover` (без `partial/*.json`):**
   - Парсери `run_emergency`, `run_planned` і `run_gpv_today` **не змінюються** і не пишуть жодних проміжних файлів статистики протягом доби.
   - Оскільки [rollover.py](../src/core/rollover.py) о `00:03` уже отримує повні сирі архіви `data/archive/{emergency,planned,gpv}/(D-1).json` (з усіма подіями, `last_seen_at`, `generated_at` і `grid_48`), уся добова та тижнева статистика обчислюється **виключно** в `run_daily_rollover` напряму з сирих архівів. Це на 100 % виключає конфлікти запису й незбіги дат при catch-up.
3. **Опівнічне зведення, Day-0 bootstrap та self-healing у `run_daily_rollover` (о `00:03`):**
   - **Day-0 bootstrap (`_initialize_showcase`):** на порожній директорії `data/` (0 сирих архівів) `_initialize_showcase()` створює валідні стартові заглушки `data/stats/daily.json` (`status: "waiting"`, `is_final: false`, `date: null`, усі 3 секції з `data_available: false`, `coverage: "missing"`), `data/stats/weekly.json` (`status: "waiting"`, `covered_days: 0`, `recompute_frozen: false`) та `data/status/stats.json` (`status: "ok"`, `source_state: null`), щоб `manifest.json` і `watchdog` коректно працювали з першого запуску.
   - **Порядок усередині catch-up-циклу** для кожної доби `step_date` (`rollover.py:698-734`):
     1. Виконуються всі три `_advance_address_dataset("emergency", ...)`, `_advance_address_dataset("planned", ...)`, `_advance_gpv_dataset(...)`, які створюють/гарантують сирі архіви за `D-1 = step_date - 1 day` (`data/archive/{emergency,planned,gpv}/(D-1).json`). *(Сирі архіви лишаються write-once імутабельними знімками джерела.)*
     2. **Після** готовності всіх трьох сирих архівів за `D-1` викликається `finalize_daily_stats(data_dir, day=D-1, ...)`, яка будує фінальний добовий підсумок за `D-1` напряму з сирих архівів (`observed_until_at` береться з `max(last_seen_at)` подій або `generated_at` відповідного архіву `D-1`), ставить `is_final: true`, `finalized_at`, `revision` і записує через `write_json_if_changed`:
        - `data/archive/stats/(D-1).json` *(похідний архів: перезаписується, якщо зросла `revision` або змінився алгоритм/виправлено збій)*;
        - для останнього кроку (`offset == gap_days`) — `data/stats/daily.json` (фінальний звіт за щойно завершену добу `D-1`).
     3. Якщо завершено календарний тиждень `Пн–Нд` (наприклад, настав понеділок `step_date.weekday() == 0` або тижневий архів за щойно завершений ISO-тиждень ще відсутній), `finalize_weekly_stats(...)` агрегує 7 сирих архівів `[Пн..Нд]` у `data/stats/weekly.json` і `data/archive/stats/weekly/YYYY-Www.json` (через `write_json_if_changed`).
   - **Self-healing до раннього виходу (`rollover.py:645`):**
     - Наявний ранній вихід спрацьовує, коли `last_rollover_date == effective_date and _all_showcase_present(data_dir)`.
     - **Обов'язкова зміна:** перед раннім виходом перевіряти предикат `_stats_ready(data_dir, effective_date, tz)` (наявність та актуальність `archive/stats/(D-1).json`, `stats/daily.json` за `D-1` та `stats/weekly.json` за останній завершений тиждень `Пн–Нд`). Якщо хоча б одного файлу бракує або `revision` застаріла — виконується тільки `backfill/finalize` статистики **без повторної ротації сирих зрізів**, оновлюється `refresh_manifest` і `status/stats.json`.
   - **Retention у `prune_retention()`:**
     - `data/archive/stats/YYYY-MM-DD.json` зберігається `retention.stats_days` (`30` днів);
     - `data/archive/stats/weekly/YYYY-Www.json` зберігається `retention.stats_weekly_weeks` (`12` тижнів), парсер імен — `_parse_iso_week_stem()`;
     - тижні, чиї дати виходять за межі 30-денного вікна добових сирих архівів, отримують `recompute_frozen: true` і автоматично не перераховуються.
   - **Маніфест та статус:** `refresh_manifest()` включає `stats/daily` та `stats/weekly` у `SHOWCASE_DATASETS`; окремо оновлюється `data/status/stats.json` (`contour: "stats"`, `record_telemetry=True`).

### III.2. Методика чесного підрахунку (`src/core/analytics.py`)

1. **Одиниця обліку та поділ контурів:**
   - Адресна одиниця: унікальний будинок `(settlement_id, normalized_street_key, house_token)`. *(Де `normalized_street_key` береться за єдиною функцією нормалізації профілю, а зміна редакторського правила не повинна непомітно спотворювати історичний день — використовується канонічна нормалізована назва зі збереженого архівного зрізу).*
   - Секції `emergency` і `planned` у `daily.json` і `weekly.json` рахуються **незалежно** й не сумуються у фальшивий спільний `total` (оскільки аварійні й планові роботи на одній адресі можуть перетинатися).
2. **Обробка `houses: []` (вулиці без номерів):**
   - Подія з `houses: []` збільшує `unique_streets` і `streets_without_house_numbers` (`+1`), але **не** створює фіктивних будинків у `unique_houses` і не спотворює `avg_hours_per_house`.
   - При `data_available: true` і `unique_houses == 0`: `avg_hours_per_house = 0.0`, `max_hours = 0.0`, `max_hours_settlement = null`. При `data_available: false`: усі числові метрики тривалості та `*_count` = `null`.
3. **Скасовані адресні події (`state == "canceled"`):**
   - Не враховуються у відключення; потрапляють лише в `canceled_count`.
4. **Точні інтервали, обрізання доби та `interval union`:**
   - Усі інтервали обрізаються по `[00:00, 24:00)` у часовій зоні `Europe/Kyiv` через `day_bounds(target_date, tz)` ([clock.py](../src/core/clock.py#L71)) — це коректно рахує реальну тривалість навіть у 23- та 25-годинну добу.
   - Початок інтервалу: `starts_at`. Кінець для завершених подій (`restored`, `completed`): `resolved_at`; для подій із відомим прогнозом (`active`, `upcoming` з `ends_at != null`): `ends_at`.
   - Для кожного унікального будинку за добу всі його інтервали об'єднуються (`interval union`), тож два пересічні або послідовні відключення одного будинку рахуються як `1` у `unique_houses`, `2` у `house_outage_occurrences`, а години не дублюються.
5. **Події без часу завершення (`ends_at == null`, рішення 8А):**
   - Оскільки `last_seen_at` ([identity.py](../src/core/identity.py#L347)) фіксує лише час останнього прогону парсера, а не доведений час відновлення, **незакриті події з `ends_at == null` і `resolved_at == null` виключаються з точних метрик** `avg_hours_per_house`, `max_hours`, `active_window_hours`, `total_house_hours`.
   - Замість цього вони обліковуються окремо: `has_open_ended_events: true`, `open_ended_events_count`, `open_ended_unique_houses`, `estimated_open_ended_house_hours` (оцінка по `min(last_seen_at, day_end)`), щоб споживач і мешканець бачили чесне розмежування факту й оцінки.
6. **Межа повноти для `planned` за `D-1`:**
   - Архів `planned/(D-1).json` фіксує стан робіт на момент останнього спостереження доби / опівнічної ротації (окремі раптові зміни могли надходити через `upcoming.json`).
   - Секція `planned` обов'язково містить `coverage` (`"state_at_rollover"` або `"missing"`), `observed_until_at` (максимальний `last_seen_at` або `generated_at` зрізу) та чесне формулювання у `summary_text` («зафіксовано до закриття доби»).
7. **Правила секції `gpv` (рішення 9А та 10А):**
   - `duration_semantics: "wall_clock_capsules_30m"`: кожен символ `"0"` у `grid_48` дорівнює `0.5` капсуло-години за настінним часом `Europe/Kyiv` (узгоджено з ADR-005).
   - Якщо статус архіву ГПВ ∈ `{"waiting", "stale", "error"}` або архів відсутній: `data_available: false`, `coverage: "missing"`, `avg_outage_hours: null`, `by_subqueue: null` (порожня сітка `"1"*48` при `waiting` ніколи не видається за «0 годин відключень»).
   - Якщо статус архіву ГПВ == `"canceled"`: `data_available: true`, `canceled: true`, `coverage: "partial"`; зберігаються реальні `"0"`-капсули, які вже відбулися до часу скасування (оскільки `apply_block` у [modes.py](../src/core/gpv/modes.py#L92-L101) зануляє лише хвіст після `effective_time`).
8. **Тижнева агрегація (`Пн–Нд`):**
   - `unique_houses_week` обчислюється безпосередньо множиною унікальних адрес із 7 добових сирих архівів `[Пн..Нд]` (ніколи арифметичною сумою 7 днів).
   - У `period` фіксуються `from`, `to`, `covered_days`, `expected_days: 7`, `missing_days[]`, `recompute_frozen: bool`.

### III.3. Контракти JSON і міграція `config.yaml`

Усі схеми (Draft 2020-12) додаються до `schemas/`:
- `schemas/stats-daily.schema.json` — `data/stats/daily.json` та `data/archive/stats/YYYY-MM-DD.json`.
- `schemas/stats-weekly.schema.json` — `data/stats/weekly.json` та `data/archive/stats/weekly/YYYY-Www.json`.

**Обов'язковий інваріант маніфесту:** верхньорівневе поле `status` у `daily.json` і `weekly.json` приймає **лише** значення з [manifest.schema.json](../schemas/manifest.schema.json#L27) (`ok`, `waiting`, `stale`, `canceled`, `error`). Частковість даних передається виключно полями `data_available` і `coverage` усередині секцій.

**Приклад `data/stats/daily.json` (зафіксовані контракти 7Б-1, 8А, 9А, 10А):**
```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "date": "2026-12-01",
  "generated_at": "2026-12-02T00:03:12+02:00",
  "finalized_at": "2026-12-02T00:03:12+02:00",
  "revision": 1,
  "status": "ok",
  "is_final": true,
  "emergency": {
    "data_available": true,
    "coverage": "complete",
    "observed_until_at": "2026-12-01T23:00:10+02:00",
    "events_count": 12,
    "canceled_count": 0,
    "affected_settlements": 12,
    "unique_streets": 74,
    "unique_houses": 1166,
    "house_outage_occurrences": 1166,
    "streets_without_house_numbers": 0,
    "has_open_ended_events": true,
    "open_ended_events_count": 1,
    "open_ended_unique_houses": 18,
    "estimated_open_ended_house_hours": 36.0,
    "avg_hours_per_house": 4.2,
    "max_hours": 6.0,
    "max_hours_settlement": "с. Іршики",
    "active_window_hours": 7.3,
    "total_house_hours": 4897.2,
    "by_settlement": [],
    "summary_text": "Аварійні за 01.12.2026: 12 н.п., 74 вулиці, 1 166 будинків; підтверджено в середньому 4.2 год без світла (+ 1 незакрита подія без часу завершення)."
  },
  "planned": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "observed_until_at": "2026-12-01T21:20:08+02:00",
    "events_count": 11,
    "canceled_count": 0,
    "affected_settlements": 10,
    "unique_streets": 26,
    "unique_houses": 538,
    "house_outage_occurrences": 538,
    "streets_without_house_numbers": 1,
    "has_open_ended_events": false,
    "open_ended_events_count": 0,
    "open_ended_unique_houses": 0,
    "estimated_open_ended_house_hours": 0.0,
    "avg_hours_per_house": 8.0,
    "max_hours": 8.0,
    "max_hours_settlement": "м. Старокостянтинів",
    "active_window_hours": 8.0,
    "total_house_hours": 4304.0,
    "by_settlement": [],
    "summary_text": "Планові за 01.12.2026 (зафіксовано до закриття доби): 10 н.п., 26 вулиць, 538 будинків (+ 1 вулиця без номерів); тривалість 8.0 год."
  },
  "gpv": {
    "data_available": true,
    "coverage": "complete",
    "canceled": false,
    "source_slice_status": "updated",
    "duration_semantics": "wall_clock_capsules_30m",
    "revision": 2,
    "avg_outage_hours": 7.5,
    "min_outage_hours": 6.0,
    "max_outage_hours": 9.0,
    "by_subqueue": {
      "1.1": { "outage_hours": 7.5, "light_hours": 16.5 }
    },
    "summary_text": "ГПВ за 01.12.2026 (ред. №2): у середньому 7.5 капсуло-год без світла (від 6.0 до 9.0 по підчергах)."
  }
}
```

**Приклад `data/stats/weekly.json` (тиждень `Пн–Нд`, ISO-архів `YYYY-Www.json`):**
```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "iso_week": "2026-W49",
  "period": {
    "from": "2026-11-30",
    "to": "2026-12-06",
    "covered_days": 7,
    "expected_days": 7,
    "missing_days": [],
    "recompute_frozen": false
  },
  "generated_at": "2026-12-07T00:03:15+02:00",
  "finalized_at": "2026-12-07T00:03:15+02:00",
  "revision": 1,
  "status": "ok",
  "emergency": {
    "data_available": true,
    "coverage": "complete",
    "events_count": 38,
    "canceled_count": 2,
    "affected_settlements": 24,
    "unique_houses_week": 1840,
    "house_outage_occurrences": 2615,
    "total_house_hours": 11240.5,
    "avg_hours_per_affected_house": 6.1,
    "open_ended_events_count": 1,
    "estimated_open_ended_house_hours": 36.0,
    "peak_day": { "date": "2026-12-02", "unique_houses": 1166, "total_house_hours": 4897.2 },
    "top_settlements": [],
    "days": [
      { "date": "2026-11-30", "data_available": true, "events_count": 0, "unique_houses": 0, "avg_hours_per_house": 0.0, "total_house_hours": 0.0 }
    ],
    "summary_text": "Аварійні за тиждень 30.11–06.12.2026: 38 подій у 24 н.п., зачеплено 1 840 унікальних будинків (11 240.5 будинко-годин)."
  },
  "planned": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "events_count": 41,
    "canceled_count": 1,
    "affected_settlements": 19,
    "unique_houses_week": 1320,
    "house_outage_occurrences": 1790,
    "total_house_hours": 13680.0,
    "avg_hours_per_affected_house": 10.4,
    "open_ended_events_count": 0,
    "estimated_open_ended_house_hours": 0.0,
    "peak_day": { "date": "2026-12-02", "unique_houses": 538, "total_house_hours": 4304.0 },
    "top_settlements": [],
    "days": [],
    "summary_text": "Планові за тиждень 30.11–06.12.2026 (зафіксовано до закриття діб): 41 робота у 19 н.п., 1 320 унікальних будинків."
  },
  "gpv": {
    "data_available": true,
    "coverage": "complete",
    "duration_semantics": "wall_clock_capsules_30m",
    "covered_days": 7,
    "avg_daily_outage_hours": 7.2,
    "total_hours_by_subqueue": { "1.1": 50.5, "1.2": 52.0 },
    "days": [],
    "summary_text": "ГПВ за тиждень 30.11–06.12.2026: у середньому 7.2 капсуло-год/добу по громаді."
  }
}
```

**Міграція `config.yaml` і `src/core/config.py`:**
Оскільки `load_config()` ([config.py](../src/core/config.py)) суворо валідує секції та поля `RetentionConfig` і `WatchdogConfig`, в одному узгодженому PR додаються:
- у `retention`: `stats_days: 30`, `stats_weekly_weeks: 12`, `subqueues_changes_days: 30`, `subqueues_archive_days: 30`;
- нова секція `stats`: `weekly_recompute_weeks: 4`;
- у `watchdog`: `stats` (`scheduled_run: "00:03"`, `grace_minutes: 120`) та `subqueues-sync` (`scheduled_runs: ["05:48", "14:48"]`, `grace_minutes: 60`).
*(У `load_config` передбачаються безпечні дефолти для нових полів `retention` і `stats` на випадок запуску зі старішими тестовими `config.yaml` у юніт-тестах, із відповідними тестами у `test_config.py`.)*

### III.4. Матриця відмов, тести, міграція та відкат `stats`

| Сценарій / відмова | Поведінка `analytics.py` / `rollover.py` | Результат у `daily.json` / `weekly.json` / `status/stats.json` |
|---|---|---|
| Day-0 bootstrap (порожня `data/`, 0 сирих архівів) | `_initialize_showcase()` створює стартові заглушки `daily.json` і `weekly.json` | `status: "waiting"`, `data_available: false`, `coverage: "missing"`; `status/stats.json` = `"ok"` (без хибного Issue) |
| Штатний спокійний день (`archive/gpv/(D-1).json` існує зі `status: "waiting"`) | Порожня сітка `"1"*48` не видається за `0` годин | `gpv.data_available: false`, `avg_outage_hours: null`, **`status/stats.json` = `"ok"`** (без хибного Issue) |
| Фізично відсутній файл сирого архіву `archive/<ds>/(D-1).json` | Секція позначається `data_available: false`, `coverage: "missing"`, години = `null`; інші секції рахуються чесно | `daily.json` з `status: "ok"`, але `coverage: "missing"`; **`status/stats.json` = `"attention"`** (`watchdog` відкриває Issue про пропущене архівування) |
| Пошкоджений або нечитабельний архів `D-1` | Попередній валідний `daily.json` зберігається; `status/stats.json` = `"error"` | Помилка логується; `watchdog` відкриває Issue |
| Пропущений запуск `00:03` (catch-up через 3 дні) | `run_rollover` послідовно закриває `D-3`, `D-2`, `D-1` і перераховує тиждень | Усі 3 архіви `archive/stats/*` та `weekly.json` відновлені |
| Скрипт впав між ротацією зрізів і фіналізацією `stats` | На наступному `ensure_rollover()` `_stats_ready()` повертає `False` до раннього виходу | Дораховується тільки відсутня/застаріла статистика без повторного зсуву зрізів |
| ГПВ має `status: "canceled"` | Рахуються лише реальні `"0"`-слоти, що вже сталися до часу скасування | `gpv.canceled: true`, `gpv.data_available: true`, `coverage: "partial"` |
| Подія триває через північ або через DST-перехід | Обрізання по `[00:00, 24:00)` `Europe/Kyiv`; для ГПВ — настінні капсуло-години | Точна тривалість `1.0 год` у `D` і `3.0 год` у `D+1`; тести `2026-03-29` та `2026-10-25` |
| Перерахунок тижня старшого за 30 днів | Не вистачає первинних сирих архівів | Тиждень позначений `recompute_frozen: true`, не перезаписується |

- **Міграція та backfill:** при першому запуску після впровадження модуля `run_daily_rollover` автоматично виконує одноразовий backfill добової статистики (`archive/stats/*.json`) та доступних тижнів (`archive/stats/weekly/YYYY-Www.json`) з наявних 30-денних архівів `emergency`/`planned`/`gpv` у гілці `data`.
- **Відкат:** достатньо видалити записи `stats/*` із `SHOWCASE_DATASETS` і прибрати виклик фіналізації; наявні зрізи `emergency`/`planned`/`gpv` залишаються повністю незмінними.

---

## Частина IV. Зведена таблиця «Радіус ураження»

| Файл / компонент | Функція / символ | Зміна | Хто тестує |
|---|---|---|---|
| [config.yaml](../config.yaml), [config.py](../src/core/config.py) | `RetentionConfig`, `StatsConfig`, `SubqueuesConfig`, `WatchdogConfig`, `load_config` | Нові секції/поля `subqueues`, `stats`, `retention.*`, `watchdog.*` із безпечними дефолтами | `test_config.py`, `test_contracts.py` |
| `schemas/` | `subqueue-{tree,registry,changes,state,review,excluded}.schema.json`, `stats-{daily,weekly}.schema.json`, [status.schema.json](../schemas/status.schema.json) | 8 нових схем (6 для `subqueues`, 2 для `stats`) + 7 контурів у `status.schema.json` (`subqueues-sync`, `stats`) | `validate_schemas.py`, `test_contracts.py` |
| `data/reference/subqueues_rules/` *(новий, лише у `main`)* | `settlement-overlay.json`, `house-rules.json` | Ручні правила `Overlay` (67 н.п., 4 села-тезки, фільтр будинків); залишаються лише в `main` (не копіюються в `data` через `daily-rollover.yml`) | `tools/subqueues_profile_audit.py` |
| [terms.yaml](../terminology/terms.yaml), [terms.schema.json](../terminology/terms.schema.json), [naming-rules.md](../terminology/naming-rules.md) | `enum.subqueue_id`, `term.gpv`, `data_branch`, нові терміни й поля | Дедуплікація `SUBQUEUE_IDS`, виправлення `code_refs`, мітка гілки `data`, правило англ. докстрінгів | [term_lint.py](../tools/term_lint.py), [term_render.py](../tools/term_render.py) |
| `src/core/constants.py` *(новий)* | `SUBQUEUE_IDS`, `ALL_LIGHT_GRID_48` | Єдине джерело констант (реекспорт у `gpv/grammar.py` та `rollover.py`) | `term_lint.py`, `test_gpv.py` |
| [community.py](../src/core/community.py), [build_profile.py](../tools/profile_builder/build_profile.py) | `_PREFIX_PATTERNS`, `canonicalize_street_prefix` | Додавання префікса `алея` (`алея Хохтіф`), фікс `вул. Красносільська`, `бул.Острозького` → `вул. Острозького`, `вул. Кріпосний вал.`, патерн `урочище` | `test_community.py`, `test_normalize.py` |
| `src/core/houses.py` *(новий)*, [normalize.py](../src/core/normalize.py) | `classify_house_token`, `normalize_houses` | Єдиний класифікатор будинків для `subqueues` і `emergency`/`planned` (5 житлових класів `house`, `house_frac`, `block`, `entrance`, `apartment` + `excluded` + `review`, зі збереженням `ambiguous_range` й нестандартних токенів у адресних подіях) | `test_houses.py` (≥ 45 тестів), `test_normalize.py` |
| `src/core/guards.py` *(новий)* | `evaluate_subqueue_guards` | Загальні кількісні запобіжники (`67/67`, `unique_keys`, `churn`, `vanished`) | `test_subqueues_guards.py` |
| `src/core/subqueues/` *(новий)* | `xlsx.py`, `fetch.py`, `overlay.py`, `engine.py`, `serialize.py` | Безпечний OOXML-читач, percent-encoding + `Referer` у `fetch.py`, `Base+Overlay`, імутабельний `street_id`, diff `changes.json`, `state.json` | `test_subqueues_*.py` |
| `src/core/analytics.py` *(новий)* | `build_daily_stats`, `build_weekly_stats`, `build_waiting_stats_placeholders` | Чисте ядро добової та тижневої аналітики напряму з сирих архівів + Day-0 заглушки (без `datetime.now` і мережі) | `test_analytics.py` |
| [storage.py](../src/core/storage.py) | `SHOWCASE_DATASETS` | Реєстрація `subqueues/{tree,registry,changes}` і `stats/{daily,weekly}` | `test_storage.py`, `test_manifest.py` |
| [manifest.py](../src/core/manifest.py) | `normalize_manifest_status` | Покращене повідомлення `ValueError` зі списком дозволених статусів | `test_manifest.py` |
| [status.py](../src/core/status.py) | `ContourName`, `ALLOWED_CONTOURS` | Додавання `"subqueues-sync"` та `"stats"` (разом 7 контурів) | `test_status.py` |
| [rollover.py](../src/core/rollover.py) | `_initialize_showcase`, `_parse_iso_week_stem`, `prune_retention`, `_stats_ready`, `run_rollover` | Day-0 заглушки `stats`, фіналізація `stats/daily` (D-1) і `stats/weekly` (`Пн–Нд`), self-healing до раннього виходу, retention `changes.json`, `archive/subqueues/<YYYY-MM-DD>_<sha8>.json.gz`, `archive/stats/weekly/YYYY-Www.json`, `write_json_if_changed` | `test_rollover.py`, `test_analytics_rollover.py` |
| `src/runners/` | `run_subqueues_sync.py` *(новий)*, `run_daily_rollover.py` | Новий CLI-раннер із `--local-xlsx` і `--accept-mass-change`; парсери `emergency`/`planned`/`gpv-today` не змінюються | Інтеграційні тести раннерів |
| [watchdog.py](../src/core/watchdog.py) | `WATCHDOG_CONTOURS`, `_slots_for_day`, `evaluate_all_contours` | Контроль 7 контурів (`subqueues-sync`, `stats`), алерт GitHub Issue при `guard_failed` | `test_watchdog.py` |
| [panel.py](../src/core/panel.py), [panel.yml](../.github/workflows/panel.yml) | `_CONTOUR_ORDER`, `_COPY_DIRS`, секції панелі | Даними-керовані секції, картки `subqueues-sync` і `stats`, показ `reference_version` і зведень, копіювання `subqueues/` і `stats/`, тригер `subqueues-sync` у `panel.yml` | `test_panel.py` |
| `.github/workflows/subqueues-sync.yml` *(новий)* | `schedule` + `workflow_dispatch` | Крон `05:48` / `14:48` (Kyiv), `concurrency: { group: data-branch, cancel-in-progress: false }` | Пробний `workflow_dispatch` + CI lint |
| [sources.py](../local-inspector/inspector/sources.py), UI інспектора | `_route_json_path`, таблиці перегляду | Підтримка 4-сегментних архівів `archive/stats/weekly/YYYY-Www.json`, відображення `subqueues` і `stats` без копіювання важких JSON у SQLite | Тести `local-inspector` |
| [validate_schemas.py](../tools/validate_schemas.py), [test_contracts.py](../tests/unit/test_contracts.py) | `main()`, `test_all_schemas_valid`, `test_doc_examples_validate_against_schemas` | Перевірка множини імен схем замість `len == 8`; валідація нових JSON-прикладів у `docs/07` | CI |
| `docs/00..19`, [README.md](../README.md), [AGENTS.md](../AGENTS.md), `schemas/README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `SOURCES.md`, `NOTICE`, `SECURITY.md`, [docs/adr/0001](adr/0001-architecture-and-owner-decisions.md) | — (документація) | **Етап 0.8:** скоуп, контракти/терміни, операції, історичні маркери, структура під двомовність (uk→en) за [docs/19](19-core-docs-transformation.md) | `check_links`, `term_lint`, `term_render --check`, `validate_schemas`; DoD docs/19 §11 |

---

## Частина V. Єдина дорожня карта етапів та машино-перевірюваний DoD

### V.1. Послідовність етапів реалізації

> Робочі чеклісти для реалізації збережені у локальних скілах: [contract-sync-checklist](../.agents/skills/contract-sync-checklist/SKILL.md) та [subqueues-xlsx-audit](../.agents/skills/subqueues-xlsx-audit/SKILL.md).

| Етап | Зміст робіт | Критерій готовності (DoD етапу) |
|---|---|---|
| **Етап 0. Спільний фундамент і прибирання** | `src/core/constants.py`, `naming-rules.md` (правило мови докстрінгів + §3.1), фікс `алея Хохтіф` / `вул. Красносільська` / `бул.Острозького` / `вул. Кріпосний вал.` / `урочище Новики`, гнучка перевірка схем у `test_contracts.py`, підготовка `rollover.py` та `manifest.py`. | Усі наявні тести + `term_lint.py` і `validate_schemas.py` зелені. |
| **Етап 0A. Офлайн-аудит реального XLSX (Gate для `subqueues`)** | **Виконано (GO, 2026-12-02)** на `Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx` у `tmp/subqueues_audit/`: перевірено OOXML-контейнер, `67/67` н.п., 4 села-тезки, усі 14 739 токенів та приватність метаданих. | **Пройдено — GO.** Зафіксовано в Частині II.1 та скілі `subqueues-xlsx-audit`. |
| **Етап 0.8. Перегляд та внесення змін в основну документацію проєкту** | Скоуп/ADR, контракти й терміни (16 схем, 7 контурів, `terms.yaml`/`docs/14`), операції (`exit`-коди, `ETag`, discovery, `fallback`), історичні маркери `docs/15/16`, готова структура для двомовності (uk — джерело, en — похідна). Деталі — [docs/19](19-core-docs-transformation.md), хвилі W0–W5. | **Виконано 2026-12-03 (W0–W5).** 0 суперечностей між документами (`docs/13` §9.1); `check_links`/`term_lint`/`term_render --check`/`validate_schemas`/`check_i18n` зелені; en-пілот `docs/00`/`docs/01`. |
| **Етап 1. Контракти та ядро `stats`** | Схеми `stats-{daily,weekly}.schema.json`, `status.schema.json` (`stats`), оновлення `terms.yaml`, `docs/07`, `docs/14`, `config.yaml`, `config.py`; реалізація чистого `src/core/analytics.py` напряму з сирих архівів. | `validate_schemas.py`, `term_lint.py`, `test_contracts.py`, `test_analytics.py` (включно з DST і `ends_at: null`) зелені. |
| **Етап 2. Інтеграція `stats` у `rollover`, `watchdog`, `panel`** | Day-0 заглушки у `_initialize_showcase`, фіналізація D-1 + тижнева агрегація `YYYY-Www.json` + self-healing до раннього виходу у `rollover.py`, реєстрація у `storage.py`, контур `stats` у `watchdog.py` та `panel.py`, backfill (без змін у парсерах `emergency`/`planned`/`gpv-today`). | Golden-тест переходу `Нд → Пн`, тест Day-0 та самовідновлення після збою, `pytest`, `ruff`, `mypy --strict` зелені. |
| **Етап 3. Контракти `subqueues`, OOXML-читач і єдиний класифікатор будинків** | Схеми `subqueue-*.schema.json` (разом з `aliases` у `tree.json` та `etag`/`last_modified` у `state.json`), контур `subqueues-sync` у `status.schema.json`, канонізація термінів у `terms.yaml`/`docs/14`/`docs/07`; реалізація `src/core/subqueues/xlsx.py` + синтетичні OOXML-фікстури + єдиний `src/core/houses.py` (із делегуванням із `normalize.py`). *(Нормативні `ADR-009`, `docs/01`, `docs/11`, `SOURCES.md` уже закрито в Етапі 0.8.)* | `validate_schemas.py`, `term_lint.py`, OOXML-тести (`sharedStrings`, `inlineStr`, numeric `<v>`, sparse `r`, zip-bomb, HTML) та ≥ 45 тестів `houses.py` + `test_normalize.py` зелені. |
| **Етап 4. Рушій `subqueues`, `guards`, `state.json` та `rollover`** | `overlay` (`Base + Overlay`), `fetch.py` (percent-encoding + `Referer`), `engine.py` (імутабельний `street_id`, детектор перейменувань, `miss_count`), `guards.py`, `run_subqueues_sync.py` (`--local-xlsx`), обрізання/pinning `changes.json` та `archive/subqueues/*.json.gz` у `rollover.py`. | Тести ідемпотентності (exit `10`, стабільний `sha256`), збоїв (exit `1`/`2`), `changes.json` > 30 днів; успішна приймальна перевірка на реальному XLSX через `--local-xlsx` у `tmp/subqueues_audit/`. |
| **Етап 5. Інтеграція `subqueues-sync` у `panel`, `watchdog` і CI** | Картка `subqueues-sync` і блок змін у `panel.py`, тригер у `panel.yml`, алерти `guard_failed` у `watchdog.py`, workflow `subqueues-sync.yml`. | Пробний запуск `subqueues-sync.yml` через `workflow_dispatch` з GitHub Actions до ввімкнення регулярного крону; повністю зелений CI та коректний рендер панелі. |
| **Етап 6 *(окремо після v1)*. `local-inspector`** | Розширення `_route_json_path` для 4-сегментних архівів, вкладки `subqueues` і `stats`, очищення знахідок `ruff`. | Тести та лінт у `local-inspector` зелені. |
| **Беклог v2 *(після стабільного v1)*** | Окреме дослідження живих API `hoe.com.ua` (`subqueues-verify`) та опціональна ініціатива двомовного шару `uk/en`. | Окреме планування та затвердження. |

### V.2. Машино-перевірюваний Definition of Done (фінальна прийомка)

Кожен етап і фінальний PR реалізації вважаються завершеними лише за умови зеленого виконання всіх команд у середовищі проєкту (`.venv\Scripts\python.exe`):

```powershell
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m ruff check src tests tools
.venv\Scripts\python.exe -m ruff format --check src tests tools
.venv\Scripts\python.exe -m mypy --strict src tools tests
.venv\Scripts\python.exe tools/validate_schemas.py
.venv\Scripts\python.exe tools/term_lint.py
.venv\Scripts\python.exe tools/term_render.py --check
.venv\Scripts\python.exe tools/check_links.py
.venv\Scripts\python.exe tools/check_i18n.py
```

> `check_i18n.py` — структурна перевірка двомовного шару (`docs/en/` за `po4a.cfg`); до етапу B2 вона **soft-fail** і не блокує реліз.

> **Політика `local-inspector` (рішення D3):** це окремий пакет із власним `.venv` і власним git-репозиторієм; він **не входить** до CI та DoD проєкту (ruff/mypy/pytest вище його не покривають). За потреби для нього створюється окремий workflow; його правки не блокують етапи `docs/17`.

---

## Додаток А. Журнал опрацьованих зауважень і перевірених фактів у коді

### А.1. Трасування зауважень аудиту та технічного розбору

| Джерело зауваження | Суть проблеми | Як закрито в цьому плані |
|---|---|---|
| `P17-01` | Зміна меж `docs/01` не затверджена ADR | Частина 0 (§0.1 п.1, §0.2 проєкт `ADR-009`, §0.3 план правки `docs/01`) |
| `Б-1`, `Б-2`, `P17-02` | `street_id` як хеш поточної назви ламається при перейменуванні + ризик колізії 8 hex | Частина II.4 (імутабельний `street_id`, `id_derivation`, детектор колізій → 12 hex, заборона перепризначення) |
| `Б-3`, `P17-03` | Невизначений контракт і власник `state.json` | Рішення 3А + Частина II.2 п.4 (`schemas/subqueue-state.schema.json`, єдиний writer `run_subqueues_sync`) |
| `Б-6`, `P17-04` | `guard_failed` не є валідним `SourceState` | Частина I (§0.7 зауваження) + II.2 п.5 (`status="error"`, `source_state="ok"`, `details.guard_failed=true`) |
| `P17-05`, `Б-21` | Контури зашиті в коді, `watchdog`, `panel`, схемах | Рішення 6А (`subqueues-sync`) + 12Б (`stats`) + Частина IV («Радіус ураження») |
| `Б-5`, `P17-06` | Недостатній контракт безпечного OOXML без `openpyxl` | Частина II.3 (`zipfile + lxml`, `.xlsx` only, `r` sparse cells, `sharedStrings`+`inlineStr`, zip-bomb, XXE, HTML → `layout_changed`) |
| `Б-7`, `P17-07` | Розбіжність `889` vs `732+` вулиць, нечіткі правила нової вулиці й префіксу `алея` | Рішення 4А + Частина I.0.4 (фікс підтвердженого `алея Хохтіф`) + II.1 (Етап 0A) + II.4 (`street_match`) |
| `Б-8`, `P17-08` | Відсутня матриця відмов і збереження вітрин при збою XLSX | Частина II.5 і II.7 (матриця відмов) |
| `Б-9`, `P17-09` | Обрізання `changes.json` має бути лише в `run_daily_rollover` | Частина II.5 п.2 (`prune_subqueues_history` у `rollover.py` з pinning) |
| `Б-4` | Дублювання `SUBQUEUE_IDS` і відсутність перевірки Python ↔ `terms.yaml` | Частина I.0.1 і I.0.2 (`src/core/constants.py` + перевірка в `term_lint.py`) |
| `Б-19`, `P18-01` | `ends_at: null` не має завищувати точні години до півночі | Рішення 8А + Частина III.2 п.5 (окремий бакет `open_ended_*`) |
| `Б-20`, `P18-02` | Неоднозначна семантика ГПВ під час DST | Рішення 9А + Частина III.2 п.7 (`wall_clock_capsules_30m` + тести 23/25 год) |
| `Б-22`, `P18-03` | 30 днів первинних архівів vs 12 тижнів зведень | Рішення 11А + Частина III.1 (`recompute_frozen: true` для тижнів > 30 днів) |
| `Б-14`, `P18-04` | Парсер імен у `prune_retention()` не підтримує `YYYY-Www` | Рішення 11Б + Частина I.0.6 (`_parse_iso_week_stem()`) |
| `Б-13`, `P18-05` | Ранній вихід `run_rollover()` пропустить self-healing статистики | Частина III.1 п.3 (`_stats_ready()` перед раннім виходом) |
| `Б-15`, `P18-06` | Кілька writer-ів спільного `daily.json` | Рішення 7Б-1 без `partial/*` (єдиний writer `run_daily_rollover` напряму з сирих архівів; парсери не змінюються) |
| `Б-10`, `Б-16`, `P18-07`, `P18-08` | Статус у маніфесті, топологія запису, семантика покриття | Частина III.1–III.3 (наявні 5 статусів + `data_available`/`coverage`) |
| `Б-23`, `P18-09` | `planned` за `D-1` не гарантує робіт, які надійшли після останнього прогону | Частина III.2 п.6 (`coverage: "state_at_rollover"`, `observed_until_at`) |
| `Б-17`, `Б-18`, `P18-10` | `waiting` не можна показувати як `0`, а `canceled` ГПВ зберігає минулу частину | Рішення 10А + Частина III.2 п.7 |
| `Б-24`, `P18-11` | Суворість `load_config()` для нових ключів | Частина III.3 (міграція `config.yaml` + `config.py` з дефолтами в одному PR) |
| `Б-11`, `Б-12`, `P18-12` | Хардкод `len == 8` схем у CI, послідовність фіналізації D-1 після `_advance_*` | Частина I.0.5 (`REQUIRED_SCHEMAS`) + III.1 п.3 (після `_advance_*`, перезаписуваний `archive/stats/*`) |

### А.2. Три факти, уточнені прямою перевіркою коду

1. **`local-inspector` не має `NameError`:** перевірка [sources.py](../local-inspector/inspector/sources.py#L145) показала, що функція `load_from_git_data_branch` визначена на рядку 145 (виклик на рядку 334 валідний). Реальна необхідна правка там — розширити `_route_json_path` (рядки 134–139) для 4-сегментних шляхів `archive/stats/weekly/YYYY-Www.json`.
2. **Приклад `weekly.json` у чернетці `docs/18` уже містив `status` і `generated_at`:** це зауваження з первинного текстового аудиту знято як неактуальне для тексту, залишено загальний інваріант маніфесту.
3. **Баг `"вул. алея Хохтіф"` підтверджений у даних:** у [community-profile.json](../data/reference/community-profile.json#L204-L205) справді зафіксовано `"full_name": "вул. алея Хохтіф"` при `"алея Хохтіф"` у кеші РЕМ — виправлення включено до Етапу 0.4.

### А.3. Оновлення плану 2026-12-02

1. Додано **Етап 0.8 — перегляд та внесення змін в основну документацію проєкту** (детальний план — [docs/19](19-core-docs-transformation.md); результати незалежної ревізії — [docs/18](18-subqueues-readiness-review.md)).
2. Зафіксовано мовну модель: **українська — джерело істини, англійська — похідна**; реєстр [terms.yaml](../terminology/terms.yaml) уже двомовний (uk/en), переклад документів (`po4a`) не блокує v1 і готується на Етапі 0.8 (B0–B1).
3. Ураховано результати незалежної перевірки: живий XLSX = локальний (`sha256`), уточнені числа (≈14 508–14 634 адрес; 701 пара/699 канонічних вулиць; 301 numeric-значення), `mypy src tests` — 1 помилка, `local-inspector` — 36 знахідок `ruff`, `pytest` у пісочниці частково обмежений ACL. Повний перелік — [docs/18](18-subqueues-readiness-review.md).
