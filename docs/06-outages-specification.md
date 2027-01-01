# 06. Специфікація парсерів аварійних і планових знеструмлень

> Актуально · Оновлено: 2027-01-01 · Джерело істини: цей документ + `schemas/address-slice.schema.json`

Два окремі парсери — **аварійні** (`emergency`) і **планові** (`planned`) — видають результат
за єдиним стандартом JSON із поділом на добові зрізи та історією змін.

---

## 1. Чому два парсери

| Ознака | Аварійні | Планові |
|---|---|---|
| `TypeId` | `1` | `2` |
| Поява | раптово, будь-коли | заздалегідь (3–7 днів) |
| Обсяг | 0–кілька | десятки, пагінація |
| Адреси | від будинку до села | довгі списки + технічний шум |
| Час завершення | часто зсувається/зникає | стабільний |

---

## 2. Параметри запитів

- Обидва запити до `POST /shutdown/eventlist` є **stateless** (попередній `GET /shutdown/all` для cookie чи CSRF не потрібен) і **обов'язково** передають непорожній `DateRange` (інакше сервер повертає `not_selected`):
  - Emergency: `TypeId=1`, `RemId=12`, `DateRange = D … D+1` (формат `DD.MM.YYYY - DD.MM.YYYY`), `PageNumber=1..N`.
  - Planned: `TypeId=2`, `RemId=12`, `DateRange = D … D+7`, `PageNumber=1..N`.

---

## 3. Єдиний конвеєр рядка

```text
1. Цілісність відповіді (ok / empty / layout_changed / blocked / http_error)
2. Територіальний фільтр (КАТОТТГ)
3. Виключення → заміни → нормалізація будинків
4. Event Identity Resolution
5. Розподіл за зрізами + changes
```

- `http_error` / `layout_changed` / `blocked` → **запуск завершується помилкою без перезапису** даних.
- Колонки таблиці `/shutdown/eventlist` визначаються динамічно з `<thead>` (`EventlistColumnMap`, fallback лише для фрагментів без `<thead>`); невідомі заголовки або зсув колонок у тілі таблиці трактуються як `layout_changed`.
- `empty` (штатне «Відключень не знайдено») → успішна перевірка з порожнім списком; раніше активні
  аварії доби переводяться в `restored`.

---

## 4. Event Identity Resolution (нормативно)

```text
base_key = "|".join([kind, settlement_id, created_raw or "", ",".join(sorted(normalized_streets))])
hash6    = sha1(base_key.encode("utf-8")).hexdigest()[:6]

candidates = усі нетермінальні події (upcoming, active) того ж kind + settlement,
             де jaccard(streets) >= 0.6
             і |starts_at - candidate.starts_at| <= 120 хв

match  → reuse event_uid / event_id (при кількох: max(jaccard), далі min(|Δt|), далі min(event_uid));
         фіксація time_changed / rescheduled у changes[]
else   → event_uid = event_id = "{em|pl}-{settlement_id}-{YYYYMMDDTHHMM}-{hash6}"
```

- `event_uid` — незмінний первинний ID, присвоєний при першому спостереженні.
- `event_id` — поточний канонічний ID; у нормі дорівнює `event_uid`, змінюється лише при об'єднанні/розділенні подій.
- `previous_ids[]` — аудит перейменувань (поповнюється **лише** при merge/split, не при звичайному match).
- Пороги (`0.6`, `120 хв`) — у конфігу.

---

## 5. Зрізи та конвеєр планових

```text
planned/upcoming.json  --(00:03, фільтр D+1)-->  planned/tomorrow.json  -->  planned/today.json  -->  archive/planned/D.json
(горизонт D+2..D+7)                                  (D+1)                       (D)
```

Під час опівнічної ротації (`00:03`) `rollover` формує `planned/tomorrow.json` фільтрацією подій з `upcoming.json`, що перетинають нову добу `D+1`, а в `upcoming.json` залишає події горизонту `D+2..D+7`.
Для `emergency/tomorrow.json` штатний стан — `status: "ok", events: []` на дату `D+1`; події потрапляють туди лише тоді, коли `ends_at` активної аварії перетинає північ.

Умова входження події у добу `D`:
```text
starts_at < D_end  ТА  (ends_at > D_start  АБО  ends_at == null)
```
> Незакриті події з `ends_at == null` переносяться в `today.json`, доки лишаються `active`, але **не** потрапляють у майбутні зрізи `tomorrow.json` та `upcoming.json` (`include_open_ended_carryover=False`).

Приклади:
- `28.11 09:00–17:00`: 27.11 → `tomorrow`, після півночі → `today`.
- `27.11 19:30 → 28.11 12:00`: одночасно в `emergency/today` і `emergency/tomorrow`.

---

## 6. Повний «зліпок доби» і стани

`today.json` — накопичувальний: **жодна подія не видаляється до 24:00**, змінюється лише `state`.

| Стан | Значення |
|---|---|
| `upcoming` | заплановано пізніше сьогодні; рядок є на сайті |
| `active` | триває зараз у межах прогнозу |
| `active` + `is_overdue: true` | час завершення минув понад допуск (`grace = 30 хв`), але рядок ще на табло РЕМ |
| `completed` | завершено за фактом зникнення з табло; `resolved_at` заповнено |
| `restored` | аварію усунено достроково; `resolved_at` заповнено |
| `canceled` | запланований запис знято до початку; `resolved_at` заповнено |

> `is_overdue` — обов'язкове поле типу `boolean` у кожній події: `true`, лише коли `state == "active"`, `ends_at != null` і `now > ends_at + grace` (`30 хв` у конфігу); для `ends_at == null` та всіх не-`active` станів завжди `false`. Для термінальних станів (`completed`, `restored`, `canceled`) `resolved_at` є обов'язковим.

---

## 7. Зміни (`changes`)

| Тип | Опис |
|---|---|
| `added` | нова подія |
| `time_changed` | зміна часу завершення (`previous_ends_at`, `new_ends_at`) |
| `addresses_changed` | зміна переліку вулиць/будинків |
| `state_changed` | перехід стану (напр. `upcoming → active`) |
| `restored` | дострокове відновлення |
| `canceled` | скасування джерелом |
| `rescheduled` | перенесення часу початку |

---

## 8. Кілька населених пунктів в одному записі

Якщо першоджерело перелічує кілька н.п. в одному рядку — **розділяємо на кілька подій**
(по одному `territory`), зв'язаних спільним `group_id = "grp-" + sha1(source_row_key.encode("utf-8")).hexdigest()[:8]`. Схема лишається однолокаційною (`event_id` — per-settlement, `group_id` — спільний).

---

## 9. Пагінація

- Запит наступних сторінок — лише за наявності блоку переходів.
- Planned проходить усі сторінки діапазону `[D, D+7]`.
- Запобіжники: жорсткий ліміт `max_pages` (типово `50`), зупинка на порожній або повторній сторінці (за `sha256` тіла таблиці), пауза `300–1000 мс` із jitter та повага до `Retry-After`.

---

## 10. Сортування та групування

- Спочатку **Адміністративний центр**, далі — старостинські округи й села за абеткою.
- Усередині н.п. — вулиці за абеткою, будинки — природним порядком.

---

## 11. Крайові випадки

- Порожній час завершення → `ends_at: null` (стан «до відновлення»).
- Дублікати в межах одного запуску → злиття за `event_id`.
- Багатоденна аварія → присутня в обох зрізах із точними мітками.
- Запис зник до початку → `canceled`; після початку → `completed`/`restored`.

Деталі контрактів — [`docs/07`](07-data-contracts.md); крони — [`docs/08`](08-scheduling-and-operations.md).
