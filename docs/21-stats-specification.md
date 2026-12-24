# 21. Специфікація модуля аналітики (`stats`)

> Статус: **актуально** · Клас: **нормативний** · Оновлено: 2026-12-24 · Джерело істини: цей документ + [`schemas/stats-daily.schema.json`](../schemas/stats-daily.schema.json) + [`schemas/stats-weekly.schema.json`](../schemas/stats-weekly.schema.json) + [`schemas/stats-monthly.schema.json`](../schemas/stats-monthly.schema.json) + [`schemas/stats-ops-weekly.schema.json`](../schemas/stats-ops-weekly.schema.json) · Мова: uk

---

## 1. Призначення та межі модуля

Модуль **`stats`** формує похідну добову (`data/stats/daily.json`), тижневу (`data/stats/weekly.json`) і місячну (`data/stats/monthly.json`) аналітику електропостачання у **Старокостянтинівській міській територіальній громаді** (`UA68040390000011141`, 67 н.п. — м. Старокостянтинів і 22 старостинські округи).

Ключові межі за [`ADR-009`](adr/0001-architecture-and-owner-decisions.md):

1. **Без нових HTTP-запитів:** аналітика будується виключно з наявних архівів, статусів, телеметрії та довідників.
2. **Без зміни первинних зрізів:** модуль не модифікує `data/emergency/*`, `data/planned/*`, `data/gpv/*` і `data/subqueues/*`.
3. **Єдиний writer:** фіналізацію та ротацію архівів виконує лише `run_daily_rollover` (у складі [`daily-rollover.yml`](../.github/workflows/daily-rollover.yml), а також самовідновлення `ensure_rollover()` за пропущеної доби).
4. **Розділення відповідальностей (`ST-13`):**
   - [`src/core/analytics.py`](../src/core/analytics.py) — **чисте ядро**: не звертається до файлової системи, мережі чи `datetime.now()`; приймає розпарсені словники й часову зону `Europe/Kyiv`.
   - [`src/core/stats_pipeline.py`](../src/core/stats_pipeline.py) — **I/O-пайплайн**: читає сирі архіви, підбирає історичну версію `subqueues` на добу `D`, завантажує телеметрію та профіль округів, записує `data/archive/stats/*`, вітрини `data/stats/*` і статус `data/status/stats.json`.

---

## 2. Вхідні джерела та історична відтворюваність (`ST-12`)

Для обчислення аналітики доби `D` (`YYYY-MM-DD`) пайплайн використовує чотири джерела:

| Джерело | Шлях у гілці `data` / `main` | Призначення |
|---|---|---|
| Сирі зліпки доби `D` | `archive/{emergency,planned,gpv}/YYYY-MM-DD.json` | Події аварійних/планових і 48-капсульний ГПВ |
| Історичний довідник підчерг | `archive/subqueues/<YYYY-MM-DD>_<sha8>.json.gz` (або `subqueues/registry.json`) | Мапінг адрес у 12 підчерг, що діяв на добу `D` |
| Телеметрія контурів | `operational/telemetry/YYYY-MM-DD.jsonl` | Фактичні збої джерела/парсингу для оцінки `coverage` |
| Профіль громади | `reference/community-profile.json` | Прив'язка `settlement_id` до 23 одиниць (`okrug_id`, `okrug_name`) |

### Правило вибору версії довідника підчерг для доби `D`

Щоб перерахунок попередніх тижнів (`weekly_recompute_weeks`) лишався детермінованим і не переносив майбутні правки XLSX на минулі доби:

1. Із `archive/subqueues/*.json.gz` та `subqueues/registry.json` (за його `reference_version`) формується набір кандидатів `(ref_date, path)`.
2. Обирається найпізніший знімок, у якого `ref_date <= D`.
3. Якщо доба `D` передує найпершому збереженому архівному знімку (`ref_date <= D` відсутні), як fallback використовується найранніший доступний знімок (для уникнення порожніх тижневих метрик на стику запуску архіву).
4. Якщо довідника `subqueues` взагалі немає (`registry_index is None`), секції `emergency`/`planned`/`gpv` обчислюються без полів `subqueues`, а опційна коренева секція `combined` не формується.

---

## 3. Модель часу, інтервалів та DST (`ST-1`)

Усі часові обчислення ведуться в часовому поясі **`Europe/Kyiv`** із урахуванням переходів на літній/зимовий час (доби тривалістю `23`, `24` або `25` годин).

### 3.1. Кліппінг і стани подій

Кожна подія адресного зрізу переводиться в інтервал `[starts_at, end_dt)`, який обрізається межами доби `day_bounds(D, tz)` = `[D 00:00, D+1 00:00)`:

| `event.state` | Верхня межа `end_dt` | Участь у метриках |
|---|---|---|
| `completed` (`ST-1`) | `min(resolved_at, ends_at)` (якщо обидва є; інакше наявне поле) | Входить у `total_house_hours` і `combined`. Обрізання по `resolved_at` прибирає завищення, коли світло повернули раніше планового строку. |
| `restored` | `resolved_at` (fallback: `ends_at`) | Входить у `total_house_hours` і `combined`. |
| `active` / `upcoming` з відомим `ends_at` | `ends_at` | Входить у підтверджені/зафіксовані `total_house_hours` (для `planned` — `coverage: "state_at_rollover"`). |
| Відкрита подія (`end_dt is None`) | оцінка `last_seen_at` (fallback: `starts_at`) | **Не входить** у `total_house_hours` і `combined`; фіксується окремо в `open_ended_events_count`, `open_ended_unique_houses` та `estimated_open_ended_house_hours`. |
| `canceled` | — | Враховується лише у `canceled_count`. |

### 3.2. Перетин і злиття інтервалів

Для кожного будинку `HouseKey` усі його інтервали в межах доби `D` сортуються й зливаються функцією `merge_intervals()` до непорожніх інтервалів без перетину, після чого тривалість сумується в годинах (`UTC`-різниця в секундах / `3600`). Завдяки цьому кілька одночасних або накладених подій на одному будинку не подвоюють його тривалість без світла.

---

## 4. Адреси, ключі та виключення (`ST-4`)

1. **Уніфікація будинку:** кожен токен із `houses[]` пропускається через [`houses.classify_house_token()`](../src/core/houses.py), що усуває різночитання форматування на кшталт `"28/1"` і `"28 / 1"` або `"5a"` (латиниця) і `"5А"` (кирилиця).
2. **Канонічний ключ будинку (`HouseKey`):** `(settlement_id, normalize_lookup_text(street), house_key)`.
3. **Матчинг із `subqueues` через аліаси:** `SubqueuesRegistryIndex` індексує кожен будинок довідника не лише за `canonical_street`, а й за всіма його `aliases` (`lookup_to_canonical`), тому події зі старою або варіантною назвою вулиці точно потрапляють на той самий запис довідника в `combined`.
4. **Нежитлові об'єкти (`disposition == "excluded"`):** технічні токени (гаражі, бокси, опори, приміщення тощо), які класифікувалися як `"excluded"`, відфільтровуються з лічильника незіставлених житлових будинків `unmatched_event_houses`.

---

## 5. ГПВ у будинко-годинах (`ST-5`)

Оскільки первинні зрізи `gpv` містять лише 12 підчерг (без адрес), оцінка впливу ГПВ на житловий фонд будується в `stats` через активний знімок `SubqueuesRegistryIndex`:

1. **Семантика тривалості:** `duration_semantics = "wall_clock_capsules_30m"`; кожен символ `"0"` у 48-символьному `grid_48` дорівнює `0.5` год.
2. **Мультипідчергові будинки:** якщо в довіднику для будинку вказано кілька підчерг (наприклад, `["2.1", "2.2", "4.1"]`), для нього будується об'єднана сітка (`_combine_subqueue_grids`): слот вважається знеструмленим (`"0"`), якщо знеструмлена **хоча б одна** з його підчерг.
3. **Метрики секції `gpv`:**
   - у `daily.json`: `affected_houses` (кількість будинків реєстру з `> 0` год ГПВ за добу), `total_house_hours`, `avg_hours_per_house`, `registry_reference_version`;
   - у `weekly.json` і `monthly.json`: `total_hours_by_subqueue` (сумарні години за кожною з 12 підчерг), опціональне nullable-поле `houses_by_subqueue` (кількість будинків еталонного реєстру періоду, закріплених за кожною підчергою `"1.1"…"6.2"`, незалежно від наявності відключень; обчислюється з `SubqueuesRegistryIndex.tuple_counts`), опціональне nullable-поле `days[].hours_by_subqueue` (добові години відключень по кожній із 12 підчерг у `[0, 24]` для теплової матриці й діапазону пікового дня; `null` для недоступної доби), `affected_houses_week` / `affected_houses_month` (унікальні будинки реєстру, що мали `> 0` год ГПВ хоча б в одну добу періоду), сумарне `total_house_hours`, `avg_hours_per_affected_house`, `registry_reference_version`. Мультипідчергові будинки входять у лічильник кожної своєї підчерги, тому порівняння `sum(houses_by_subqueue.values()) > combined.total_registry_houses` слугує точним тригером наявності мультипідчергових будинків (при `==` кожен будинок має рівно 1 підчергу). За відсутності реєстру або даних періоду поле `houses_by_subqueue` дорівнює `null`.

---

## 6. Сукупна метрика `combined`, округи `by_okruh` і частка громади (`ST-6`, `ST-7`, `ST-8`)

### 6.1. Сукупне об'єднання `combined` (`ST-6`)

Для кожної доби `D` формується інтервальне об'єднання трьох джерел без подвійного підрахунку:

$$\text{Union}_D(h) = \text{merge\_intervals}\big(\text{GPV}_D(h) \cup \text{Emergency}_D(h) \cup \text{Planned}_D(h)\big)$$

- **Скасований ГПВ:** якщо `gpv.canceled == true`, його графік до скасування **не включається** у `combined`, адже ГПВ у підсумку було скасовано.
- **Перетин (`overlap_house_hours`):**
  $$\text{overlap} = \max\Big(0,\; \Sigma_{\text{окремих}} (\text{GPV} + \text{Emergency} + \text{Planned}) - \text{Union}\Big)$$
  Показує, скільки будинко-годин було б пораховано двічі при простому додаванні секцій `emergency + planned + gpv`.
- **Зіставлені vs незіставлені будинки:**
  - `affected_houses` / `affected_houses_week` у `combined` рахує **лише зіставлені з реєстром будинки** (для тижня — приведені до **останньої (еталонної) версії реєстру тижня** через прямий ключ і `aliases`), завдяки чому кожен будинок рахується один раз і `affected <= total_registry_houses` виконується за побудовою. Ключі зі старіших версій реєстру, яких немає в еталонній версії, відкидаються з лічильників будинків/округів, але їхні години залишаються у `total_house_hours`.
  - Реальні житлові будинки з `emergency`/`planned`, яких немає в реєстрі `subqueues` і які не мають `disposition == "excluded"`, виносяться в `unmatched_event_houses`, а їхні об'єднані інтервали (`Emergency ∪ Planned`) додаються до сумарного `total_house_hours` та `overlap_house_hours`.
- **DST-узгодженість у `combined`:** для всіх будинків (як із перетином подій, так і лише під ГПВ) у `combined` використовуються фактичні години в `Europe/Kyiv` (`_intervals_hours`), тоді як окремі секції `gpv` зберігають півгодинну капсульну семантику (`wall_clock_capsules_30m`).

### 6.2. Розріз за старостинськими округами (`ST-7`, `by_okruh`)

Кожен зіставлений будинок реєстру належить до однієї з **23** територіальних одиниць (м. Старокостянтинів — `okruh_id = "city_center"` + 22 старостинські округи з `community-profile.json`). У `combined.by_okruh` для кожного округу формуються:
`okruh_id`, `okruh_name`, `total_houses`, `affected_houses`, `affected_addresses_pct`, `total_house_hours`, `avg_hours_per_house`. Масив сортується за спаданням `total_house_hours`, далі `-affected_houses`, далі `okruh_id`.

### 6.3. Частка зачеплених адрес (`ST-8`)

Для `emergency`, `planned`, `combined` і кожного округу в `by_okruh` обчислюється без тихого обрізання `min(100.0, ...)`:

$$\text{affected\_addresses\_pct} = \text{round}\!\left(\frac{\text{affected\_matched}}{\text{total\_registry\_houses}} \cdot 100,\; 1\right)$$

- Чисельником для `emergency` та `planned` є кількість унікальних **зіставлених із реєстром** будинків (без незіставлених адрес і технічних виключень `disposition == "excluded"`; для тижня — приведених до еталонної версії реєстру). Поля `unique_houses` / `unique_houses_week` зберігають повну кількість спостережених токенів без зміни схеми.
- Знаменником для доби є активна версія реєстру доби, а для тижня — остання (еталонна) версія реєстру тижня.

### 6.4. Валідаційний гейт ([`src/core/stats_guard.py`](../src/core/stats_guard.py))

Перед записом `daily.json`, `weekly.json` і `monthly.json` (а також їхніх архівних копій) виконується чиста логічна перевірка інваріантів (`validate_daily_stats`, `validate_weekly_stats`, `validate_monthly_stats`, без runtime-залежності від `jsonschema`):

- усі значення `affected_addresses_pct` (`emergency`, `planned`, `combined`, `by_okruh[]`) перебувають у `[0, 100]`;
- `combined.affected_houses` / `affected_houses_week` / `affected_houses_month <= combined.total_registry_houses`;
- для кожного округу `affected_houses <= total_houses`, `Σ total_houses == combined.total_registry_houses`, `Σ affected_houses == combined.affected_*`;
- `gpv.affected_* <= combined.total_registry_houses` (коли секція `combined` присутня);
- для `weekly`/`monthly`, коли `gpv.houses_by_subqueue` не `null`: об'єкт містить точно 12 ключів `"1.1"…"6.2"` із цілими невід'ємними значеннями (без `bool`); коли присутній цілий `combined.total_registry_houses`, кожне значення `<= combined.total_registry_houses` і `sum(houses_by_subqueue.values()) >= combined.total_registry_houses` (сувора рівність `==` навмисно не вимагається через мультипідчергові будинки);
- для `weekly`/`monthly`, коли `gpv.days[i].hours_by_subqueue` не `null`: об'єкт містить точно 12 ключів `"1.1"…"6.2"` із числами (без `bool`) у `[0, 24]`; якщо `hours_by_subqueue` валідно заповнене для всіх доступних діб (`data_available: true`), сума по днях для кожної підчерги звіряється з `gpv.total_hours_by_subqueue[sq]` (допуск `0.2`);
- середні/максимальні години не перевищують DST-меж (`25.0` год/добу, `175.0` год/тиждень, `775.0` год/місяць; для `monthly` також `combined.avg_daily_hours_per_affected_house <= 25.0`, `weeks[].combined_avg_daily_hours_per_affected_house <= 25.0`, `weeks[].gpv_avg_daily_outage_hours <= 24.0`, `Σ weeks[].covered_days == period.covered_days`);
- лічильники будинків і `total_house_hours` невід'ємні;
- для `weekly`/`monthly` період звіряється з календарем (`iso_week`/`month` → `period.from`, `period.to`, `expected_days`: 7 днів для тижня, 28–31 для місяця), `period.covered_days` узгоджується з `period.expected_days` і кількістю `missing_days` (без дублікатів і дат поза періодом);
- `status: "ok"` дозволений **лише** за повного покриття (`covered_days == expected_days`, `missing_days == []`) і наявної агрегатної секції з `combined.data_available: true`; часткові періоди валідні зі `status: "waiting"` (див. §6.5);
- для `monthly`: `weeks[]` містить 4–6 неперервних фрагментів від `period.from` до `period.to` без розривів, `expected_days` кожного дорівнює довжині фрагмента, `coverage ∈ {complete, partial, missing}`, `Σ covered_days == period.covered_days`, `Σ expected_days == period.expected_days`;
- узгодженість середніх і часток (паритет із Publisher gate): `section.avg_hours_per_affected_house ≈ total_house_hours / unique_houses_*`, `combined.avg_daily_hours_per_affected_house ≈ avg_hours_per_affected_house / covered_days`, `affected_addresses_pct ≈ round(affected / total * 100, 1)` для `combined` і кожного `by_okruh[]`, `by_okruh[].avg_hours_per_house ≈ total_house_hours / affected_houses`.

У разі порушення хоча б одного інваріанта файл **не записується** (попередня валідна вітрина лишається недоторканною), а `data/status/stats.json` переводиться у `status: "error"` із переліком порушень у `details.gate_violations`. Тихе обрізання `min(100.0, ...)` та `min(24.0, ...)` прибрано.

### 6.5. Контракт готовності періоду (`src/core/stats_readiness.py`)

Єдиний чистий контракт готовності тижня/місяця, який використовують builders (`analytics.py`), `stats_guard.py`, `stats_pipeline.py` і зовнішні споживачі (Publisher gate, дайджести, моніторинг):

- `period_state(kind, payload) -> "ok" | "waiting"` — рішення лише за покриттям: календарна довжина періоду з `iso_week`/`month`, `period.covered_days == period.expected_days == calendar_days`, `period.missing_days == []`, `combined.data_available is True`. Будь-який частковий/неповний payload → `"waiting"`; для невідомого `kind` — `ValueError`.
- `period_ready(payload) -> bool` — визначає `kind` за наявністю `iso_week`/`month`, вимагає `payload.status == "ok"` **і** `period_state(kind, payload) == "ok"`. Частковий період або застарілий `status: "ok"` → `False`.
- `analytics.build_weekly_stats` / `build_monthly_stats` ставлять `status` через `period_state`: повний період із `combined.data_available: true` → `"ok"`, частковий → `"waiting"` (раніше `"ok"` ставився вже за `covered_days > 0`).
- Обидві функції реекспортуються з `src/core/stats_guard.py` (`from src.core.stats_guard import period_ready, period_state`).
- `combined.data_available` — частина контракту: без зіставленого агрегату (`combined` відсутній, якщо немає довідника `subqueues`) період не може бути `ready`, навіть якщо всі календарні дні мають хоч один контур.

### 6.6. Місячна аналітика (`stats/monthly.json`)

Місячний зріз будується безпосередньо із сирих добових архівів календарного місяця (`build_monthly_stats`), а не сумуванням тижневих архівів:

- `period` має ті самі 6 полів, що й `weekly` (`from`, `to`, `covered_days`, `expected_days` у `28..31`, `missing_days`, `recompute_frozen: true`);
- `weeks[]` — 4–6 календарних Пн–Нд фрагментів, обрізаних межами місяця, з `covered_days`, `expected_days`, `coverage`, `combined_avg_daily_hours_per_affected_house` і `gpv_avg_daily_outage_hours`. Значення `coverage = "complete"` ставиться лише коли в кожній добі фрагмента доступні **усі три контури** (`emergency` і `gpv` у стані `complete`, `planned` наявний і не `partial`) та відсутні збої телеметрії;
- у `emergency` / `planned` (і для `weekly`, і для `monthly`) `unique_houses_week` / `unique_houses_month`, `avg_hours_per_affected_house` і `top_settlements[]` канонізують **зіставлені з реєстром** адреси через еталонний реєстр періоду (`aliases`), але **зберігають `unmatched`-адреси** поза реєстром; чисельник `affected_addresses_pct` рахує лише зіставлені з реєстром будинки без `excluded`;
- у `combined` додається `avg_daily_hours_per_affected_house = round((matched_hours_sum / affected_houses_month) / covered_days, 1)` (та сама «чиста» формула за зіставленими будинками еталонного реєстру місяця, що й `avg_hours_per_affected_house`);
- **Чернетка (draft) vs вітрина (showcase).** `archive/stats/monthly/YYYY-MM.json` створюється для останнього завершеного календарного місяця як **чернетка**, якщо місяць ще неповний: `status: "waiting"`, `period.recompute_frozen: false`. Вітрина `data/stats/monthly.json` оновлюється **лише** для повного непошкодженого місяця, який готовий (`status: "ok"`, `period_ready == true`: `covered_days == expected_days`, `missing_days == []`, `combined.data_available: true`); часткова чернетка вітрину не оновлює й не створює. Попередня повна вітрина (напр., за листопад) лишається недоторканною, поки наступний місяць не стане повним.
- **Заморозка.** `period.recompute_frozen: true` ставиться лише коли місяць повний (`len(raw_archives) == expected_days`, без пошкоджених сирих діб) **або** коли настала дата завершення (`monthly_completion_deadline` = перше число наступного місяця + `retention.monthly_completion_grace_days`, за замовчуванням 7 днів). Неповний місяць до дедлайну лишається `recompute_frozen: false` і автоматично перезбирається при появі нових сирих діб (`_stats_ready` повертає `False`, доки кількість сирих діб у місяці не збігається з `period.covered_days`). На дедлайн неповний місяць заморожується зі `status: "waiting"` і без вітрини.
- **Bootstrap-tail guard.** Після дедлайну новий неповний місячний архів не створюється з нуля (наприклад, при першому запуску на даних лише за останній день місяця); `_stats_ready` вважає такий стан готовим, щоб не запускати нескінченний перезбір. Повний місяць створюється завжди.
- **`_stats_ready` і чернетка.** Наявність чернетки без вітрини є готовим станом (для незамороженої чернетки — лише коли кількість сирих діб у місяці дорівнює `covered_days`); для замороженого повного місяця зі `status: "ok"` вимагається актуальна вітрина `stats/monthly.json` за цим місяцем.

---

## 7. Покриття даних, телеметрія та життєвий цикл (`ST-3`)

### 7.1. Семантика `data_available` і `coverage`

- `data_available: false` завжди означає **«дані відсутні»** (`coverage: "missing"`), а не «відключень було 0». Якщо зріз доступний, але подій справді не було, маємо `data_available: true` і `events_count: 0`.
- Значення `enum.coverage`:
  - `complete` — повні архівні дані за період без збоїв телеметрії;
  - `state_at_rollover` — типова полнота для `planned` (знімок вітрини на момент закриття доби `00:03`, адже планові події не мають архіву кожної інтраденної зміни);
  - `partial` — дані неповні (ГПВ `canceled`, відсутній `grid_48` для частини підчерг у ГПВ, неповний тиждень `< 7` діб, або зафіксовані збої телеметрії);
  - `missing` — сирі архіви за добу/тиждень відсутні.

### 7.2. Вплив телеметрії (`ST-3`)

Для кожної секції підраховується `telemetry_issues_count` за записами `operational/telemetry/YYYY-MM-DD.jsonl` відповідного контуру (`emergency`, `planned`, `gpv-today`/`gpv`):

- Запис вважається збоєм, якщо `source_state` не входить у `{"ok", "empty", null}` (тобто `blocked`, `layout_changed`, `http_error`, `maintenance`) **або** `status` входить у `{"degraded", "error"}`.
- Нормальний стан `source_state: "empty"` (`status: "ok"`) означає, що сайт відповів коректно і подій не було — **збоєм не вважається**.
- Якщо `telemetry_issues_count > 0`, то `coverage = "complete"` автоматично знижується до `"partial"` (стани `"state_at_rollover"`, `"partial"` і `"missing"` зберігаються).

### 7.3. Статуси, retention і заморозка тижнів

- **`data/status/stats.json`:** `ok` (усе обчислено без пропусків і попереджень), `attention` (відсутній сирий архів за `D-1` або `community-profile.json` недоступний за наявного реєстру `subqueues` — `by_okruh` відкочується до н.п.), `error` (збій валідаційного гейту або пошкоджений JSON сирого архіву; попередня валідна вітрина зберігається недоторканною). Якщо архів тижня ще не існує, а одна доба тижня пошкоджена, тиждень формується з позначкою неповних даних (`missing_days` / `partial`), але статус лишається `error` із `details.corrupt_days`. У `details` також фіксуються `gate_violations`, `warnings`, `registry_retroactive_days` і `weekly_registry_dropped_keys`.
- **Готовність для дайджестів у `details`:** `details.weekly_digest` і `details.monthly_digest` — завжди об'єкти для очікуваного періоду (останній завершений ISO-тиждень / календарний місяць), кожен із точними ключами `{period, covered_days, expected_days, ready, frozen, revision}`. `ready = period_ready(payload)` (лише повний період зі `status: "ok"` і `combined.data_available: true`), `frozen = period.recompute_frozen is True`. Якщо архів відсутній або пошкоджений: `period` = очікуваний id (`YYYY-WNN` / `YYYY-MM`), `covered_days`/`expected_days`/`frozen`/`revision` = `null`, `ready = false`. Вкладеного ключа `digest_readiness` немає.
- **Retention ([`config.yaml`](../config.yaml)):** сирі архіви (`archive_days`), добова аналітика (`stats_days`) та історичні знімки підчерг (`subqueues_archive_days`) зберігаються **35 днів**; тижневі `archive/stats/weekly/` і `ops/` — **12 тижнів**; місячні `archive/stats/monthly/` — **14 місяців** (`stats_monthly_months`). Захист даних попереднього календарного місяця (`archive/{emergency,planned,gpv}/*.json`, `operational/telemetry/*.jsonl`, знімки `archive/subqueues/*.json.gz` включно з базовим `<= 1-го числа`) діє **за часом** до `monthly_completion_deadline` = перше число наступного місяця + `retention.monthly_completion_grace_days` (за замовчуванням `7`), навіть якщо чернетка `archive/stats/monthly/YYYY-MM.json` ще відсутня; додатково захист тримається, поки наявний місячний архів не заморожено. Після дедлайну (і за відсутності незамороженого архіву) захист припиняється. `monthly_completion_grace_days` валідується як ціле `>= 0`.
- **Заморозка тижнів і місяців та редакції (`revision`):** заморожений (`period.recompute_frozen: true`) тижневий або місячний архів **ніколи не перезаписується**. Тиждень заморожується, якщо його понеділок старіший за `reference_date − archive_days` (35 дн.); місяць — коли він повний без пошкоджених діб або коли настав `monthly_completion_deadline`. `revision` починається з `1` і збільшується на `1` лише за семантичної зміни payload (канонічне порівняння з наявним архівом ігнорує `generated_at`, `finalized_at` і сам лічильник `revision`); повторна збірка з іншими лише часовими мітками не переписує архів і не змінює `revision`. Для місячного архіву це діє і для чернетки (нові сирі дні → нова редакція), і для заморозки/переходу `waiting → ok`.
- **Маніфест і SHA-256 архівів ([`src/core/storage.py`](../src/core/storage.py), `data_contract: {major: 1, minor: 3}`):** `refresh_manifest()` публікує у `manifest.datasets` не лише вітрини (`stats/daily`, `stats/weekly`, `stats/monthly`, `stats/ops-weekly`), а й архівні зрізи `stats/weekly/<YYYY-WNN>` і `stats/monthly/<YYYY-MM>` із канонічним `sha256`; після `prune_retention` видалені архіви автоматично зникають із маніфесту. Вітрина `stats/monthly` з'являється в маніфесті лише разом із повним непошкодженим місяцем; чернетка представлена лише ключем `stats/monthly/<YYYY-MM>`.
- **Тижневі перерахунки та захист вітрини:** при кожній ротації перераховуються останні `weekly_recompute_weeks` завершені тижні (за замовчуванням `4`), вітрина `data/stats/weekly.json` містить останній завершений готовий ISO-тиждень (`Пн–Нд`). Якщо на вітрині вже лежить готовий (`status: "ok"`) тиждень, неповний тиждень (`status: "waiting"`) записується лише в архів `archive/stats/weekly/YYYY-WNN.json` і `status/stats.json.details.weekly_digest`, не перезаписуючи вітрину (за відсутності готової вітрини, наприклад на Day-0 placeholder, вітрина оновлюється).
- **Ручний бекфіл місяця:** `python -m src.runners.run_daily_rollover --month YYYY-MM [--date YYYY-MM-DD]` перебудовує `archive/stats/monthly/YYYY-MM.json` без ротації добових зрізів і без retention; для старіших за останній завершений місяць — **лише архів** (вітрина `stats/monthly.json` і `status/stats.json` не змінюються), для останнього завершеного — архів, вітрина (якщо місяць готовий) і синхронне оновлення `data/status/stats.json` (`details.monthly_digest`). JSON-відповідь у stdout містить поле `skipped_reason` (`null`, `already_frozen`, `after_grace_incomplete`, `no_raw_archives`, `corrupt_raw_existing_archive`, `gate_violation`, `unchanged`). Команда також виведена в `workflow_dispatch.inputs.month` воркфлоу [`.github/workflows/daily-rollover.yml`](../.github/workflows/daily-rollover.yml). Незавершений/некоректний `--month` → вихідний код `2`; заморожений архів не переписується; після успіху `refresh_manifest()` оновлює SHA архіву. Після збою gate — вихідний код `1`.

### 7.4. Порядок денних оновлень і самовідновлення

1. `run_daily_rollover` (або `ensure_rollover()` на старті інших runner-ів) оновлює сирі зрізи, потім `_sync_stats_for_date` будує добову, тижневу й місячну аналітику **до** `prune_retention`.
2. Якщо `last_rollover_date == effective_date` і всі вітрини присутні, виконується лише перевірка `_stats_ready`: за `False` — точковий `_sync_stats_for_date` без повторної ротації, `refresh_manifest`, оновлення `status/rollover.json`.
3. `_stats_ready` перевіряє і незаморожені часткові тижні (перезбирає, якщо кількість сирих діб тижня відрізняється від `period.covered_days` або вітрина відстає від архіву за умови дозволеного оновлення вітрини), і незаморожену місячну чернетку без вітрини (якщо кількість сирих діб у місяці збігається з `period.covered_days`); після дедлайну без архіву й за неповного місяця повертає `True` (bootstrap-tail guard). Заморожений повний місяць вимагає актуальної вітрини.
4. `prune_retention` і `prune_subqueues_history` отримують `monthly_completion_grace_days` із `config.retention`.

---

## 8. Архітектура коду, схеми та розвиток

- **Схеми контрактів:** [`schemas/stats-daily.schema.json`](../schemas/stats-daily.schema.json), [`schemas/stats-weekly.schema.json`](../schemas/stats-weekly.schema.json), [`schemas/stats-monthly.schema.json`](../schemas/stats-monthly.schema.json), [`schemas/stats-ops-weekly.schema.json`](../schemas/stats-ops-weekly.schema.json), приклади у [`docs/07-data-contracts.md`](07-data-contracts.md), терміни у [`terminology/terms.yaml`](../terminology/terms.yaml) і [`docs/14-terminology.md`](14-terminology.md).
- **Модулі Python:** [`src/core/analytics.py`](../src/core/analytics.py) (чисте ядро відключень), [`src/core/stats_readiness.py`](../src/core/stats_readiness.py) (чистий контракт готовності періоду `period_state` / `period_ready`), [`src/core/stats_guard.py`](../src/core/stats_guard.py) (чистий валідаційний гейт інваріантів; реекспортує `period_state` / `period_ready`), [`src/core/ops_analytics.py`](../src/core/ops_analytics.py) (чисте ядро операційної аналітики кронів — `ST-11`), [`src/core/stats_pipeline.py`](../src/core/stats_pipeline.py) (I/O-пайплайн із per-run кешуванням архівів і телеметрії, редакціями архівів і `backfill_monthly_stats`), [`src/core/rollover.py`](../src/core/rollover.py) (виклик `_sync_stats_for_date` і retention), [`src/runners/run_daily_rollover.py`](../src/runners/run_daily_rollover.py) (CLI ротації та `--month YYYY-MM`).
- **Реалізовано в Хвилі 3 (`2026-12-21`):**
  - **`ST-9` (`combined.unmatched_by_street`):** групування незіставлених житлових адрес подій (крім `excluded`) за `(settlement_id, street)` із лімітом `25` вулиць і до `10` прикладів будинків.
  - **Узгодженість тижневого `by_okruh`, `gpv` і `combined` при зміні реєстру посеред тижня (оновлено `2026-12-21`):** замість `union` адрес усіх версій тижня всі історичні ключі приводяться до **останньої (еталонної) версії реєстру тижня** через прямі ключі та `aliases`; це усуває подвійний підрахунок при перейменуваннях і гарантує `0 <= affected_houses <= total_houses`.
  - **`ST-11` (`data/stats/ops-weekly.json`, `archive/stats/ops/YYYY-WNN.json`):** автоматичне щотижневе зведення ефективності кронів, колізій, лагів виявлення аварій і часу появи ГПВ на основі чистого [`src/core/ops_analytics.py`](../src/core/ops_analytics.py).
