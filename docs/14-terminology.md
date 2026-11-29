# 14. Термінологія та правила найменування

> Статус: v1.0 (A.5) · Оновлено: 2026-11-29 · Джерело істини: `terminology/terms.yaml`

Цей довідник **сформований** з машинного реєстру `terminology/terms.yaml`.
У Фазі B його генеруватиме `tools/term_render.py`.
Він фіксує канонічні українські та англійські назви, визначення й аліаси.
Правила найменування — у [`terminology/naming-rules.md`](../terminology/naming-rules.md).

**Ключове правило:** `id` — незмінний ASCII-ключ. Перекладається лише `uk`/`en`, ніколи `id`.

---

## 1. Навіщо це потрібно

- Запобігає дрейфу назв між документацією, кодом, схемами та шляхами даних.
- Дає стабільні ключі для майбутньої двомовної специфікації (uk/en).
- Дозволяє автоматично перевіряти вживання термінів у Фазі B.

Поточні зафіксовані рішення:

- зовнішній ID контуру — `kebab-case` (`gpv-today`), код — `snake_case` (`run_gpv_today`);
- `event_uid` — незмінний первинний ID; `event_id` — поточний канонічний ID;
- `street` у виході = `full_name` профілю (повна назва з типом);
- `last_checked_at` — канонічне поле; `source_checked_at` — deprecated.

---

## 2. Процеси та контури

| ID | Українською | English | Код (Фаза B) | Дані |
|---|---|---|---|---|
| `process.emergency` | контур аварійних | emergency contour | `src/runners/run_emergency.py` | data/emergency/ |
| `process.planned` | контур планових | planned contour | `src/runners/run_planned.py` | data/planned/ |
| `process.gpv_today` | контур ГПВ «Сьогодні» | GPV today contour | `src/runners/run_gpv_today.py` | data/gpv/today.json |
| `process.gpv_tomorrow` | контур ГПВ «Завтра» | GPV tomorrow contour | `src/runners/run_gpv_tomorrow.py` | data/gpv/tomorrow.json |
| `process.rollover` | естафета доби | daily rollover | `src/runners/run_daily_rollover.py` | data/archive/ |
| `process.watchdog` | watchdog | watchdog | `src/runners/run_watchdog.py` | — |

---

## 3. Доменні терміни

| ID | Українською | English | Визначення | Аліаси |
|---|---|---|---|---|
| `term.gpv` | ГПВ | hourly outage schedule | Графік погодинних відключень для 12 підчерг; не містить адрес. | *графік погодинних відключень*, *погодинні відключення* |
| `term.subqueue` | підчерга | subqueue | Одна з 12 одиниць ГПВ з ідентифікатором від 1.1 до 6.2. | *черга* |
| `term.capsule` | капсула | capsule | 30-хвилинний слот доби; доба містить рівно 48 капсул. | *слот*, *півгодинний слот* |
| `term.grid_48` | сітка 48 капсул | 48-capsule grid | Рядок із 48 символів 0/1, де 1 — світло є, 0 — відключення. | *grid_48* |
| `term.interval` | інтервал | interval | Пара часів початку й завершення відключення в межах доби. | — |
| `term.emergency_outage` | аварійне знеструмлення | emergency outage | Незаплановане відключення, що з'являється на табло РЕМ у будь-який час. | *аварійні*, *аварійні відключення* |
| `term.planned_outage` | планове знеструмлення | planned outage | Заплановані ремонтні роботи, опубліковані заздалегідь. | *планові*, *планові роботи* |
| `term.community` | громада | community | Старокостянтинівська міська територіальна громада, код UA68040390000011141. | *територіальна громада*, *ТГ* |
| `term.settlement` | населений пункт | settlement | Місто або село громади з кодом КАТОТТГ. | *н.п.* |
| `term.starostynskyi_okrug` | старостинський округ | starostynskyi okrug | Адміністративна одиниця громади, що об'єднує села. | *округ* |
| `term.administrative_center` | адміністративний центр | administrative center | Головний населений пункт громади — м. Старокостянтинів. | — |
| `term.rem` | РЕМ | district of electrical networks | Район електричних мереж; RemId=12 — Старокостянтинівський РЕМ. | *район електричних мереж* |
| `term.oblenergo` | обленерго | distribution system operator | АТ «Хмельницькобленерго» — першоджерело даних. | *Хмельницькобленерго* |
| `term.primary_source` | першоджерело | primary source | Офіційна публікація обленерго на hoe.com.ua. | *джерело* |
| `term.daily_snapshot` | зліпок доби | daily snapshot | Накопичувальний today.json, у якому події живуть до 24:00. | *повний зліпок* |
| `term.cemented_past` | зацементоване минуле | cemented past | Правило, за яким денне оновлення не змінює капсули до часу набуття чинності. | *правило зацементованого минулого* |
| `term.horizon` | горизонт | horizon | Вікно майбутніх планових подій D+2…D+7. | — |
| `term.slice` | зріз | slice | Набір даних на конкретну добу: today, tomorrow або upcoming. | *добовий зріз* |
| `term.rollover` | естафета доби | daily rollover | Ротація о 00:03 — архівування D-1, tomorrow → today, upcoming → tomorrow. | *естафета*, *ротація*, *опівнічна естафета* |
| `term.contour` | контур | contour | Незалежний виконавець зі своїм кроном, статусом і файлами. | *виконавчий контур* |
| `term.watchdog` | watchdog | watchdog | Годинна перевірка свіжості статусів, що створює Issue при застаріванні. | *сторож*, *вартовий* |
| `term.provenance` | походження адреси | address provenance | Сирий текст першоджерела плюс застосовані правила перетворення. | *provenance* |
| `term.replay` | повторний прогін | replay | Перерахунок доби зі збережених сирих ревізій без мережі. | *replay* |
| `term.fixture` | фікстура | fixture | Заморожений знімок першоджерела для детермінованих тестів. | — |
| `term.unparsed_notice` | нерозпізнане повідомлення | unparsed notice | Текст ГПВ, який не розклався однозначно; зберігається без зміни графіка. | *unparsed_notice* |
| `term.event` | подія | event | Один запис про знеструмлення з адресами, часом і станом. | — |
| `term.address` | адреса | address | Вулиця з переліком будинків у межах одного населеного пункту. | — |
| `term.manifest` | маніфест | manifest | Службовий файл із хешами, часом і версіями всіх наборів. | — |

---

## 4. Поля даних

| ID | Українською | English | Визначення |
|---|---|---|---|
| `field.schema_version` | версія схеми | schema version | Версія контракту у форматі MAJOR.MINOR; поточна — 1.0. |
| `field.event_id` | канонічний ідентифікатор події | canonical event ID | Поточний публічний ідентифікатор; змінюється лише при об'єднанні/розділенні, старе значення йде в previous_ids. |
| `field.event_uid` | первинний ідентифікатор події | primary event UID | Незмінний ідентифікатор, присвоєний при першому спостереженні; зберігається назавжди. |
| `field.previous_ids` | попередні ідентифікатори | previous IDs | Історія технічних ключів події для аудиту перейменувань. |
| `field.is_overdue` | прострочено | is overdue | Ознака, що active-подія триває понад прогноз, але ще є на табло. |
| `field.group_id` | ідентифікатор групи | group ID | Спільний ключ для подій, розділених з одного багатолокаційного рядка. |
| `field.street` | вулиця | street | Повна назва вулиці з типом (напр. «вул. Острозького»); дорівнює full_name профілю. |
| `field.full_name` | повна назва | full name | У профілі — назва вулиці з типом; у виході відповідає полю street. |
| `field.houses` | будинки | houses | Перелік номерів будинків у нормалізованому вигляді. |
| `field.date` | дата зрізу | slice date | Календарна доба YYYY-MM-DD; для upcoming дорівнює null. |
| `field.generated_at` | час формування | generated at | Час останньої реальної зміни вмісту файлу. |
| `field.last_checked_at` | час останньої перевірки | last checked at | Час останньої перевірки джерела; лише у status/*.json. |
| `field.source_checked_at` | час перевірки джерела | source checked at | Синонім last_checked_at для сумісності; лише у status/*.json. |
| `field.revision` | редакція | revision | Монотонний номер редакції ГПВ у межах доби. |
| `field.revisions_summary` | зведення редакцій | revisions summary | Коротка історія редакцій ГПВ із режимом і зміненими підчергами. |
| `field.changed_subqueues` | змінені підчерги | changed subqueues | Перелік підчерг, які змінилися останньою редакцією. |
| `field.status` | стан | status | Узагальнений стан зрізу або контуру. |
| `field.contour` | контур | contour | Ідентифікатор контуру, якому належить статус. |
| `field.sha256` | хеш SHA-256 | SHA-256 hash | Хеш канонічного JSON-подання файлу (не байтів із пробілами). |

### 4.1. Застарілі позначення

| ID | Українською | Заміна | Примітка |
|---|---|---|---|
| `field.source_checked_at` | час перевірки джерела | `field.last_checked_at` | Використовуйте last_checked_at. |

---

## 5. Enum-набори

Значення enum **не перекладаються** в даних; українська колонка — лише для відображення.

### `enum.event.state` — стан події / event state

Життєвий цикл адресної події.

| Значення | Українською | English |
|---|---|---|
| `upcoming` | заплановано | upcoming |
| `active` | триває | active |
| `completed` | завершено | completed |
| `restored` | відновлено достроково | restored |
| `canceled` | скасовано | canceled |

### `enum.slice.status` — стан зрізу / slice status

Стан добового зрізу адресних даних.

| Значення | Українською | English |
|---|---|---|
| `ok` | успішно | ok |
| `waiting` | очікується | waiting |
| `stale` | застаріло | stale |
| `canceled` | скасовано | canceled |
| `error` | помилка | error |

### `enum.contour.status` — стан контуру / contour status

Узагальнений стан виконавчого контуру.

| Значення | Українською | English |
|---|---|---|
| `ok` | норма | ok |
| `degraded` | затримка | degraded |
| `attention` | увага | attention |
| `error` | помилка | error |

### `enum.source_state` — стан джерела / source state

Результат останнього звернення до першоджерела.

| Значення | Українською | English |
|---|---|---|
| `ok` | успішно | ok |
| `empty` | порожньо | empty |
| `blocked` | заблоковано | blocked |
| `layout_changed` | змінено верстку | layout changed |
| `http_error` | помилка HTTP | HTTP error |

### `enum.gpv.status` — стан ГПВ / GPV status

Стан публікації графіка на цільову добу.

| Значення | Українською | English |
|---|---|---|
| `waiting` | очікується | waiting |
| `initial` | початковий | initial |
| `updated` | оновлено | updated |
| `canceled` | скасовано | canceled |
| `expired` | прострочено | expired |

### `enum.address_status` — стан адреси / address status

Рівень довіри до нормалізованої адреси.

| Значення | Українською | English |
|---|---|---|
| `verified` | підтверджено | verified |
| `unverified_street` | непідтверджена вулиця | unverified street |
| `ambiguous_range` | неоднозначний діапазон | ambiguous range |
| `moved` | перенесено | moved |

### `enum.change_type` — тип зміни / change type

Класифікація змін у межах події.

| Значення | Українською | English |
|---|---|---|
| `added` | додано | added |
| `time_changed` | змінено час | time changed |
| `addresses_changed` | змінено адреси | addresses changed |
| `state_changed` | змінено стан | state changed |
| `restored` | відновлено | restored |
| `canceled` | скасовано | canceled |
| `rescheduled` | перенесено | rescheduled |

### `enum.gpv.mode` — режим обробки ГПВ / GPV processing mode

Режим застосування текстового блоку ГПВ до добової сітки.

| Значення | Українською | English |
|---|---|---|
| `base_schedule` | базовий графік | base schedule |
| `delta_addition` | додаткові години | delta addition |
| `intraday_override` | оперативне оновлення | intraday override |
| `text_command` | текстова команда | text command |

---

## 6. Набори даних

| ID | Українською | English | Шляхи |
|---|---|---|---|
| `dataset.emergency` | аварійні знеструмлення | emergency outages | data/emergency/today.json, data/emergency/tomorrow.json |
| `dataset.planned` | планові знеструмлення | planned outages | data/planned/today.json, data/planned/tomorrow.json, data/planned/upcoming.json |
| `dataset.gpv` | ГПВ | GPV dataset | data/gpv/today.json, data/gpv/tomorrow.json |
| `dataset.status` | статуси контурів | contour statuses | data/status/ |
| `dataset.manifest` | маніфест | manifest | data/manifest.json |
| `dataset.reference` | довідники | reference data | data/reference/ |
| `dataset.operational` | оперативний журнал | operational log | data/operational/ |
| `dataset.archive` | архів | archive | data/archive/ |

---

## 7. Як змінити термінологію

1. Змінити `terminology/terms.yaml` (єдине джерело істини).
2. Оновити цей файл генератором (`tools/term_render.py`, Фаза B) або вручну (A.5).
3. Оновити документи, схеми й код, які використовують термін.
4. Для застарілого терміна — `status: deprecated` + `replaced_by`, а не видалення.
5. Прогнати `tools/term_lint.py` (Фаза B).

---

## 8. Підготовка до двомовної специфікації

Зараз документи ведуться українською. Реєстр уже містить англійські назви й визначення,
тому в майбутньому переклад не потребуватиме перейменувань у коді чи даних.

Рекомендований конвеєр (окремий етап, не зараз):

```text
docs/*.md  →  po4a/gettext (.pot)  →  uk.po / en.po  →  docs/uk/*.md, docs/en/*.md
```

Не перекладаються: `id`, enum-значення, ключі JSON, шляхи, назви процесів.
