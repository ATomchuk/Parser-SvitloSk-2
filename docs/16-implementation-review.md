# 16. Ревізія реалізації: задум vs код (висновки та пропозиції)

> Статус: v1.0 (не нормативний документ) · Дата: 2026-11-30 · Автор: lead (агент-ревізор)
> Призначення: зіставити початкову архітектурну задумку (`docs/15` §5.2, `docs/13`, ADR) з фактичним
> кодом `src/`, виявити розбіжності, ризики й запропонувати виправлення. Пріоритет у конфліктах —
> `schemas/` > `docs/` > код, згідно з `AGENTS.md`.
>
> Цей документ **не нормативний**; він фіксує стан на момент ревізії.

---

## 1. Резюме

Ревізія охопила **13 модулів `src/core/`**, **1 runner**, **8 схем**, `config.yaml`, `pyproject.toml`,
два CI-workflow, тести та довідники. Загальний стан відповідає `docs/12` (виконано Етапи 0–3.5;
наступний — Етап 4 «Адресні парсери»).

**Головний висновок:** ядро реалізовано якісно й здебільшого точно за задумом (чисте ядро з
ін'єкцією часу/транспорту, атомарний запис, канонічний SHA-256, політесний HTTP, довідники без
геометрії OSM). Водночас виявлено **один підтверджений дефект коду** (поле `path` у `manifest.json`)
і **документаційний дрейф** архітектурного скелета (`docs/15` §5.2 не синхронізовано з фактичним
планом реалізації). Критичних блокерів (P0) не виявлено.

Оцінка відповідності «задум → код»:

| Шар | Відповідність | Коментар |
|---|---:|---|
| Чисте ядро, ін'єкція часу/HTTP | ✅ відповідає | `clock.py` (Protocol), `http.py` (transport) |
| Зберігання (атомарність, хеш) | ✅ відповідає | `storage.py`, `manifest.py` (крім `path`, див. D-1) |
| Довідники/нормалізація | ✅ відповідає | 67 н.п., 889 вулиць, без геометрії |
| Термінологія й схеми | ✅ відповідає | 8 схем, kebab/snake розведено |
| Rollover | ✅ відповідає | ідемпотентний, self-healing, тести |
| Event identity / is_overdue | ⏳ не реалізовано | відкладено на Етап 4 (очікувано) |
| Архітектурний скелет у docs | ⚠️ дрейф | `identity.py`, `gpv/`, `cli.py` змінилися (див. D-2) |

---

## 2. Методика та обсяг

- Прочитано: `docs/01`, `docs/07`, `docs/08`, `docs/09`, `docs/12`, `docs/13`, `docs/15`, ADR,
  `AGENTS.md`, усі `schemas/*.schema.json`, `terminology/naming-rules.md`.
- Прочитано весь код `src/core/*.py` та `src/runners/run_daily_rollover.py`.
- Переглянуто `config.yaml`, `pyproject.toml`, `ci.yml`, `spike-probe.yml`, тести `tests/unit/`.
- Емпірично перевірено: структуру та кількість записів `community-profile.json`, відсутність
  геометрії OSM, значення `path` у `manifest.json` (in-memory виклик `build_manifest`).

**Обмеження ревізії:**
- Повний локальний `pytest` не вдалося завершити: піщаниця DSH блокує тимчасові каталоги поза
  робочою папкою, а спроба запустити тести з `--basetemp` усередині проєкту наштовхнулась на
  обмеження прав на створену теку `.tmp_pytest`. Це обмеження середовища, а не дефект коду;
  авторитетний гейт — `ci.yml` (ruff + mypy + pytest + схеми + term_lint + check_links).
- Під час ревізії в корені проєкту залишилася порожня службова тека `.tmp_pytest` з обмеженими
  правами (створена тестовим прогоном). Її можна безпечно видалити вручну — для звичайного
  користувача (поза піщаницею) права не обмежені.

---

## 3. Що реалізовано і як це співвідноситься із задумом

### 3.1. Модулі ядра (Етап 3)

| Модуль | Задумка (`docs/15` §5.2) | Факт | Оцінка |
|---|---|---|---|
| `config.py` | dataclasses + PyYAML, без глобального стану | реалізовано, **розширено** (selectors, watchdog, identity, retention) | ✅ (+розширення) |
| `clock.py` | injectable `now()`; Europe/Kyiv | `Clock` Protocol + `SystemClock`/`FixedClock`, DST-safe `day_bounds` | ✅ |
| `http.py` | requests.Session, retry, стани джерела | + `Retry-After`, детект блокувань, `classify_eventlist_html` | ✅ |
| `html.py` | lxml-хелпери, селектори з конфігу | очищення тексту, `split_by_hr`, CSS→XPath без `cssselect` | ✅ |
| `community.py` | індекс `(settlement_id, назва) → street` | `CommunityIndex` з match settlement/street | ✅ |
| `normalize.py` | адреси, будинки, provenance | `AddressNormalizer` + `EditorialRule` + `Transformation` | ✅ |
| `identity.py` | `event_uid/event_id/previous_ids` | **відсутній** — злито в майбутній `eventlist.py` | ⚠️ D-2 |
| `gpv/` (grammar, modes, engine) | пакет ГПВ-двигуна | **відсутній** — план змінено на один `gpv_engine.py` | ⚠️ D-2 |
| `storage.py` | атомарний запис, канонічний JSON, manifest | `atomic_write_*`, `.gz`, `refresh_manifest` | ✅ (крім D-1) |
| `status.py` | суверенні статуси | `update_contour_status`, `unrecognized-addresses` | ✅ |
| `rollover.py` | єдиний власник зсуву | `run_rollover` + `ensure_rollover` | ✅ |
| `manifest.py` | (не був у скелеті явно) | `canonical_json_bytes`, `build_manifest` | ✅ (крім D-1) |

### 3.2. Runners і точки входу

| Задумка (`docs/15` §5.2) | Факт | Оцінка |
|---|---|---|
| `cli.py` — єдина точка входу | **відсутній**; кожен runner — самодостатній скрипт з `argparse` (`run_daily_rollover.py` має власний `main()`) | ⚠️ D-2 |
| `run_daily_rollover.py` | реалізовано | ✅ |
| `run_emergency.py`, `run_planned.py` | не реалізовано (Етап 4) | ⏳ очікувано |
| `run_gpv_today.py`, `run_gpv_tomorrow.py` | не реалізовано (Етап 5) | ⏳ очікувано |
| `run_watchdog.py` | не реалізовано (Етап 6) | ⏳ очікувано |

### 3.3. Довідники та операції

- `data/reference/community-profile.json` — **67 н.п., 889 вулиць, 22 округи**; структура
  (`community`, `administrative_center`, `starostynski_okruhy`) відповідає `CommunityIndex.from_dict`.
- **0 геометрії OSM** у профілі (grep `coordinates|polygon|geometry|lat|lon` — порожньо) — ADR-008 виконано.
- `config.yaml` відповідає перевіркам `test_contracts.py`; ключі watchdog `gpv-today`/`gpv-tomorrow`
  (kebab) узгоджені з `naming-rules.md` §3.1.
- `tools/` повний: `validate_schemas.py`, `term_lint.py`, `term_render.py`, `check_links.py`,
  `spike_hoe.py`, `profile_builder/build_profile.py` — усі, на які посилаються workflow, наявні.

---

## 4. Підтверджені розбіжності та дефекти

### D-1 (P2 · дефект коду · підтверджено емпірично) — `manifest.json` поле `path`

**Факт.** `docs/07` §8 визначає приклад `"path": "data/emergency/today.json"`, і unit-тест
`test_manifest.py` передає повний шлях (`("data/gpv/today.json", …)`). Але виробничий виклик
`refresh_manifest()` у [`src/core/storage.py`](../src/core/storage.py#L117) передає як перший елемент
кортежу **код набору** (`dataset_kind`: `"emergency"|"planned"|"gpv"`), а
[`src/core/manifest.py`](../src/core/manifest.py#L55-L57) кладе його у поле `path`.

**Підтвердження.** In-memory прогон `build_manifest({'emergency/today': ('emergency', payload)}, …)`
повертає `PATH FIELD = emergency` замість `data/emergency/today.json`.

**Вплив.** Схема `manifest.schema.json` вимагає лише непустий рядок, тому контрактні тести дефект
не ловлять. Споживач, який читає `manifest.json`, отримує в `path` не шлях, а код набору.

**Пропозиція.** У `refresh_manifest` формувати повний відносний шлях
(`f"data/{dataset}/{slice}.json"`), використовуючи `rel_parts`; додати контрактний тест, що
перевіряє значення `path` (а не лише валідність схеми).

### D-2 (P1 · документаційний дрейф) — скелет `docs/15` §5.2 не синхронізовано

**Факт.** Початковий скелет (`docs/15` §5.2) та `docs/13` §11 описують `identity.py`,
пакет `gpv/` (grammar/modes/engine) і `cli.py`. Фактичний план (`docs/12`, реалізація) змінився:

- Event identity злито в майбутній `src/core/eventlist.py` (Етап 4), окремого `identity.py` немає;
- пакет `src/core/gpv/` → один модуль `src/core/gpv_engine.py` (Етап 5);
- `cli.py` замінено на «кожен runner — окремий скрипт з `argparse`»;
- додано `manifest.py` (не було в скелеті §5.2).

**Вплив.** Не дефект коду, а ризик для наступних етапів: новий виконавець, орієнтуючись на
`docs/15` §5.2, може створювати модулі, які не відповідають фактичному плану `docs/12`.

**Пропозиція.** Оновити скелет у `docs/15` §5.2 (або позначити його архівним і зробити `docs/12`
єдиним джерелом структури коду), зафіксувавши остаточну форму: `eventlist.py`, `gpv_engine.py`,
без `cli.py`.

### D-3 (P3 · гігієна репозиторію) — відсутні обіцяні службові файли

`docs/15` §5.9 обіцяє `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` — на момент ревізії їх немає.
Наявні: `LICENSE` (MIT), `LICENSE-DATA`, `NOTICE`, `SOURCES.md`, `.editorconfig`, `.gitignore`,
`requirements.txt`. **Пропозиція:** додати відсутні або перенести їх у явний пункт Етапу 7.

### D-4 (P3 · структура ADR) — консолідація без оновлення плану

`docs/15` §5.9 планував 6 окремих ADR-файлів (`0001`…`0006`); фактично все зведено в один
`docs/adr/0001-architecture-and-owner-decisions.md` (ADR-001…008). Додатково в самому `docs/15` є
внутрішня неузгодженість: §5.9 перелічує 6 файлів, а §6 — таблицю з 8 рішень.
**Пропозиція:** задокументувати рішення «ADR консолідовані в один файл» (або рознести), прибрати
суперечність у `docs/15`.

### D-5 (P3 · очікувано, але під наглядом) — Event Identity та `is_overdue` ще не реалізовані

ADR-003 (base_key/hash6/jaccard/`group_id`/`previous_ids`) і ADR-005 (`is_overdue` з grace 30 хв)
у коді представлені лише конфіг-параметрами (`identity.jaccard_threshold`, `start_delta_minutes`,
`overdue_grace_minutes`). Це відповідає плану (Етап 4), але є «найбільший ще не зроблений шматок».
**Пропозиція:** на Етапі 4 реалізувати строго за ADR-003 і покрити unit + property-тестами
(детермінованість replay, відсутність дублів).

### D-6 (P3 · відкрите питання) — просування ГПВ `tomorrow → today` без скидання контексту

[`src/core/rollover.py`](../src/core/rollover.py#L448-L461) при `tomorrow → today` переносить
`status`/`revision`/`subqueues`, але не формує `changed_subqueues`/`revisions_summary` і не скидає
`revision`. Для порожньої заготовки це коректно, проте «зацементоване минуле» та інваріанти
`intervals ↔ grid_48` ще не мають наскрізних тестів (вони з'являться на Етапі 5).
**Пропозиція:** додати явний golden-тест просування ГПВ-доби з ненульовим `revision`.

---

## 5. Що відповідає задумці (підтвердження без зауважень)

1. **Чисте ядро:** у `src/core/` немає `datetime.now()`/`sys.argv`/мережі в доменній логіці — час
   через `Clock` (Protocol), HTTP через `HttpTransport` (Protocol), конфіг через `load_config`.
2. **Атомарний запис і канонічний SHA-256:** `atomic_write_bytes` (tmp → `os.replace` + `fsync`);
   `canonical_json_bytes` (`sort_keys`, `separators=(",", ":")`, `ensure_ascii=False`, без `\n`).
3. **Збій сайту ≠ «відключень немає»:** стани `http_error`/`blocked`/`layout_changed` лише
   класифікуються в `http.py`; `status.py` зберігає історію відмов (`consecutive_failures`,
   `last_success_at`) і не чіпає вітрину.
4. **Політесний HTTP і етика:** ідентифікаційний `User-Agent`, backoff, повага до `Retry-After`,
   `max_pages=50`, delay 350–800 мс, детект блокувань **без обходу** (маркери Cloudflare/reCAPTCHA).
5. **Єдиний власник ротації:** `run_daily_rollover` — єдиний власник зсуву; `ensure_rollover()`
   доступний іншим runner-ам; `--date` для backfill; ідемпотентність підтверджена property-тестом.
6. **ADR-008 (OSM):** геометрію не збережено; лише назви, ID, прапорці верифікації.
7. **Термінологія:** kebab (`gpv-today`, файл статусу) vs snake (`run_gpv_today`) розведено згідно
   з `naming-rules.md` §3.1.
8. **Тести:** unit + contract + hypothesis-property для реалізованих модулів; контрактні тести
   звіряють enum-и схем із `terms.yaml` і валідують приклади `docs/07`/`docs/03`.

---

## 6. Пріоритетні пропозиції

| # | Дія | Пріоритет | Пов'язано |
|---|---|---|---|
| 1 | Виправити `path` у `manifest.json` на повний шлях + контрактний тест | P2 → виконати до Етапу 4 | D-1 |
| 2 | Синхронізувати архітектурний скелет (`docs/15` §5.2 або `docs/12`) з фактом | P1 | D-2 |
| 3 | Зафіксувати структуру `eventlist.py` / `gpv_engine.py` / runners як єдине джерело | P1 | D-2, D-5 |
| 4 | Додати `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md` (або запланувати явно) | P3 | D-3 |
| 5 | Прибрати суперечність щодо ADR-файлів у `docs/15` §5.9/§6 | P3 | D-4 |
| 6 | Реалізувати ADR-003 (identity) + ADR-005 (`is_overdue`) на Етапі 4 з property-тестами | P1 (Етап 4) | D-5 |
| 7 | Golden-тест просування ГПВ-доби з ненульовим `revision` | P3 (Етап 5) | D-6 |

---

## 7. Питання до власника

1. **`path` у manifest** — підтверджуєте формат `data/<dataset>/<slice>.json` (як у `docs/07` §8)?
   Рекомендую так.
2. **Структура ядра** — зафіксувати `identity` окремим модулем чи злити в `eventlist.py`; `gpv_engine.py`
   як один модуль — підтверджуєте?
3. **`cli.py`** — відмовляємось від єдиної точки входу на користь окремих runner-скриптів (як зараз)?
4. **ADR** — залишаємо консолідованим одним файлом чи розносимо на окремі?
5. **Службові файли** (`SECURITY.md`/`CONTRIBUTING.md`/`CHANGELOG.md`) — потрібні зараз чи на Етапі 7?

---

## 8. Пов'язані документи

- [`docs/12-implementation-roadmap.md`](12-implementation-roadmap.md) — фактичний порядок робіт.
- [`docs/15-readiness-assessment.md`](15-readiness-assessment.md) — початкова оцінка та скелет §5.2.
- [`docs/adr/0001-architecture-and-owner-decisions.md`](adr/0001-architecture-and-owner-decisions.md) — ADR-001…008.
- [`docs/07-data-contracts.md`](07-data-contracts.md) — контракти (приклад `manifest.path`).
- [`schemas/manifest.schema.json`](../schemas/manifest.schema.json) — схема маніфесту.
