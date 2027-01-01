# 08. Розклади, операції та супровід

> Актуально · Оновлено: 2027-01-01 · Джерело істини: цей документ для операцій

---

## 1. Переваги відкритого репозиторію

1. Відсутність жорсткого ліміту хвилин GitHub Actions для відкритих репозиторіїв.
2. Прямий доступ до JSON через GitHub Pages / Raw.
3. Відсутність конфіденційних даних.

---

## 2. Зовнішні крони (час `Europe/Kyiv`)

Вбудований GitHub `schedule` запізнюється, тому основний запуск — зовнішній сервіс (`cron-job.org`)
через `workflow_dispatch`; GitHub `schedule` — **резервний**.

| Крон | Workflow | Графік | Логіка |
|---|---|---|---|
| **Rollover** | `daily-rollover.yml` | `00:03` | Ротація всіх наборів + архів + очищення |
| **GPV — Сьогодні** | `gpv-today.yml` | `01:05`, `06:05`; далі `06:35–22:35` о `:05`/`:35` | Нічна стража + денні зміни |
| **GPV — Завтра** | `gpv-tomorrow.yml` | `19:38`; далі `20:08–23:38` /15 хв | Вечірній пошук + передпівнічні правки (зсув `:08/:23/:38/:53` без колізій із `emergency` `:02/:32` і `gpv-today` `:05/:35`) |
| **Emergency** | `emergency.yml` | `06:02–23:02` /30 хв + `01:02`, `04:02` | Зліпок доби, `is_overdue` |
| **Planned** | `planned.yml` | `06:20`, `11:20`, `16:20`, `21:20` | `today`/`tomorrow`/`upcoming` |
| **Watchdog** | `watchdog.yml` | щогодини | Контроль свіжості, Issue |
| **Subqueues** | `subqueues-sync.yml` | `05:48`, `14:48` | XLSX → довідник; `exit`-контракт (§4.1) |
| **Stats** | у складі `daily-rollover.yml` | `00:03` | Похідна аналітика ([docs/21](21-stats-specification.md)) з архівів, без нових HTTP |

> **Дедуплікація резервного `schedule`:** усі 5 опитувальних workflow (`emergency`, `planned`, `gpv-today`, `gpv-tomorrow`, `subqueues-sync`) та `daily-rollover.yml` при запуску з тригером `schedule` перевіряють через GitHub Actions API останній успішний запуск: опитувальні пропускають дублікат у межах cooldown-вікна (10 хв для `emergency`/`gpv-*`, 60 хв для `planned`/`subqueues-sync`), а `daily-rollover.yml` пропускає будь-який повторний `schedule`-запуск у межах тієї самої календарної доби `Europe/Kyiv` (незалежно від затримки крону на 7–9 годин) і додатково запускається з `--quiet-noop`, щоб не перезаписувати `status/rollover.json` без змін. Резервні `cron` у `.github/workflows/*.yml` зсунуто відносно слотів `cron-job.org`.

---

## 3. Часовий пояс і DST

- Уся логіка — `zoneinfo("Europe/Kyiv")`.
- Зовнішній сервіс кронів **має бути налаштований на `Europe/Kyiv`**.
- Переходи на літній/зимовий час: можливі подвійні/пропущені спрацювання — покриваються
  **ідемпотентністю** ротації та перевіркою дати (а не сліпою довірою до годинника).
- `subqueues-sync` не залежить від UTC-години запуску: посилання на XLSX щоразу знаходиться на сторінці
  (старі файли → 404), `stats` фіналізується в `run_daily_rollover` за `Clock`, а не за cron.

---

## 4. Concurrency та Git-гігієна

- **Розділення гілок:** код і документація живуть у гілці `main`, а автоматичні дані, статуси, архіви та `.gz`-знімки бот публікує в окрему гілку **`data`**. Оперативні логи запусків (`runs/YYYY-MM-DD.jsonl`) зберігаються як артефакти GitHub Actions (10 днів) без засмічення git-історії.
- **Єдина** група для всіх записів у гілку даних:
  ```yaml
  concurrency:
    group: data-branch
    cancel-in-progress: false
  ```
  (окремі групи на workflow **не** захищають від паралельних push).
- Порядок коміту в гілку `data`:
  1. `git diff --quiet` → якщо змін немає, вихід без коміту;
  2. `git pull --rebase`;
  3. `commit`;
  4. `push` з retry.
- Коміт лише за реальної зміни даних або статусу/помилки (прапорець `--quiet-noop` у workflow пропускає запис `status/*.json`, `raw/*.html.gz` та `telemetry/*.jsonl`, якщо в поточну добу Києва чистий `ok`-прогін не змінив вітрини та `source_state`; `ensure_rollover()` на ту саму добу працює як zero-write fast-path).
- `subqueues-sync` використовує **ту саму** `group: data-branch` із `cancel-in-progress: false`.
- `panel.yml` підписано на `workflow_run` **6** data-контурів (без `Watchdog`) та пропускає збірку/деплой, якщо гілка `data` не отримала нового коміту під час тригерного запуску.

### 4.1. Контракт `exit`-кодів `subqueues-sync`

GitHub Actions вважає ненульовий код провалом кроку, тому workflow **перехоплює** код:

| Код | Значення | Дія workflow |
|---|---|---|
| `0` | успішно, дані оновлено | commit + success |
| `10` | без змін (той самий XLSX/правила) | commit лише `status/*` (за потреби) + **success** |
| `11` | `maintenance` (технічні/технологічні роботи на `hoe.com.ua`) | commit `status/*` + **success** (без падіння workflow) |
| `1` | помилка джерела / формату / мережі | commit `status/*` + failure (watchdog Issue) |
| `2` | `guard_failed` / колізія / пошкоджений `state.json` | commit `status/*` + failure (Issue з підказкою `--accept-mass-change`) |

Правило: **статус комітиться завжди**, навіть при `1`/`2`; лише після коміту job завершується з помилкою.
Fallback при стійкому `403`/WAF — `workflow_dispatch` з `--local-xlsx` (0 мережевих запитів).

### 4.2. Вихідні інтеграції (паблішер і клієнтський модуль)

Усі вихідні сповіщення виконуються з `continue-on-error: true` після успішного `push` у гілку `data` (збій доставки ніколи не ламає оновлення вітрин парсера):

- **`Publisher-SvitloSk-2` (`secrets.PUBLISHER_DISPATCH_TOKEN`):**
  - `daily-rollover.yml`, `emergency.yml`, `planned.yml`, `gpv-today.yml`, `gpv-tomorrow.yml` → `workflow_dispatch` на `publisher.yml` (`{"ref":"main","inputs":{"mode":"auto"}}`);
  - `subqueues-sync.yml` → `workflow_dispatch` на `subqueue-changes.yml` (`{"ref":"main"}`, без `mode`), **лише** коли в коміті реально змінився `data/subqueues/changes.json` (`steps.commit-data.outputs.changes_pushed == 'true'`).
- **Клієнтський модуль `SvitloSk-2` (`scripts/notify_client_module.py`, `secrets.SVITLOSK2_INGEST_URL` і `secrets.SVITLOSK2_INGEST_SECRET`):**
  - `gpv-today.yml` (`gpv/today`), `gpv-tomorrow.yml` (`gpv/tomorrow`), `daily-rollover.yml` (`gpv/today`, `gpv/tomorrow`, коли `inputs.month == ''`), плюс ручний `.github/workflows/sync-client-module.yml` (`workflow_dispatch`).

---

## 5. Свіжість панелі без шуму комітів

- Дані в гілці `data` — лише при реальній зміні або зміні статусу/помилки (`--quiet-noop` у поєднанні з `ensure_rollover()` fast-path прибирає «порожні» коміти на ту саму добу).
- Панель контролю (`status/index.html`) — build-артефакт, не комітиться в git і деплоїться окремим workflow (`panel.yml`, `concurrency: pages`) на **GitHub Pages** після реального оновлення даних (`workflow_run` 6 data-контурів із перевіркою нового коміту в `data`, при ручному `workflow_dispatch` або прямому push у `data`).
- У Pages-артефакті `panel.yml` файли `data/subqueues/{tree,registry,changes}.json` та `data/display/{today,tomorrow,summary}.json` мініфікуються без зміни `canonical_sha256` у `manifest.json` (зокрема для прямої доставки в PWA).
- `manifest.json` оновлюється лише при зміні даних.

> Це усуває суперечність «свіжа панель кожні 15 хв» vs «кілька комітів на день».

### 5.1. Що показує панель контролю (один екран)

- **Світлофор контурів:** стан (`OK` / `Затримка` / `Увага` / `Помилка джерела`), час останньої
  перевірки та час останньої реальної зміни даних — окремо для ГПВ, аварійних і планових.
- **Стан ГПВ:** графік на сьогодні (12 × 48 капсул) і статус пошуку на завтра
  (`Очікується` / `Знайдено, редакція №N`) із підсвіткою підчерг, змінених останнім оновленням.
- **Зведення адресних подій:** кількість активних/майбутніх на сьогодні, завтра та `upcoming`,
  згрупованих за містом і старостинськими округами.
- **Блок уваги редактора:** `unverified_street`, нестандартні діапазони будинків, текстові
  примітки джерела.
- **Журнал останніх змін** із 10-денного вікна контролю.
- **Картки `subqueues-sync` і `stats`:** `reference_version` XLSX, `age_days`, кількість адрес/вулиць, `guard_failed`, блок «Масові зміни (30 дн.)» (`summary.mass_changes`), свіжість аналітики.

### 5.2. Оптимізація запитів

1. **Хеш цільового блоку перед розбором:** відбиток береться лише з `.post` (ГПВ) або `tbody`
   (таблиці), без реклами й динамічних лічильників. Якщо блок не змінився, розбір не виконується.
2. **Індекс у пам'яті:** `community-profile.json`, `address-rules.json`, `exclusions.json`
   перетворюються на таблицю пошуку за ключем `(settlement_id, очищена_назва)`; жодних
   нечітких циклів або онлайн-запитів до карт під час роботи.
3. **Умовна пагінація:** наступні сторінки запитуються лише за наявності блоку переходів;
   плановий контур за один прохід оновлює `today`, `tomorrow`, `upcoming`.
4. **Умовний GET і кеш URL/заголовків новин ГПВ:** у `status/gpv-*.json → details` зберігаються `seen_news_urls`, `seen_news_titles` (`url → title`), `gpv_etag`/`gpv_last_modified` і `news_list_etag`/`news_list_last_modified` для поточної `target_date`. Повторні запуски надсилають `If-None-Match` / `If-Modified-Since` (підтримка `304 Not Modified`) і пропускають повторне завантаження новин, якщо не змінився заголовок новини й на основній сторінці ГПВ немає нерозібраного (`unparsed`) блоку, що потребує підстраховки з новин.
5. **Мінімум залежностей** і кеш GitHub Actions — час виконання кожного workflow — секунди.

---

## 6. Self-healing ротація (нормативно)

`last_rollover_date` у `status/rollover.json` фіксує **календарну добу `today`, на яку ротацію вже виконано**.

```text
for step_date in (last_rollover_date+1 .. today):
    archive(step_date - 1)  # зліпок доби → data/archive/<dataset>/YYYY-MM-DD.json
    advance(step_date)      # tomorrow → today; rebuild tomorrow(step_date+1) from upcoming
                            # keep upcoming (step_date+2..step_date+7); gpv/tomorrow = waiting;
                            # emergency/tomorrow = status:"ok", events:[] (окрім перехідних)
prune(operational, 10); prune(archive, 35)
write rollover status (last_rollover_date = today)
```

- Ідемпотентність: повторний запуск для тієї ж доби `today` не дублює архів і не перезаписує вітрини.
- `--date YYYY-MM-DD` — для backfill.
- Будь-який runner на старті (`ensure_rollover()`):
  ```text
  if last_rollover_date < today: run_rollover()
  ```

---

## 7. Watchdog

Перевірка за розкладом вікон (без хибних спрацювань у нічні паузи): алерт спрацьовує при `now > next_expected_at + grace`.

| Контур | Вікно роботи | Очікуваний інтервал | Grace |
|---|---|---|---|
| `emergency` | `06:02–23:02` | `30 хв` | `20 хв` |
| `emergency` | `23:02–06:02` | фіксовані запуски `01:02`, `04:02` | `30 хв` |
| `planned` | `06:20`, `11:20`, `16:20`, `21:20` | `6 год` (вночі `9 год`) | `30 хв` |
| `gpv-today` | `01:05–22:35` | `30 хв` (старт `01:05`, `06:05`, далі `:05`/`:35`) | `20 хв` |
| `gpv-tomorrow` | `19:38–23:38` | `30 хв` (`19:38`), `15 хв` (`20:08–23:38`) | `20 хв` |
| `rollover` | `00:03` | `24 год` | `2 год` |
| `subqueues-sync` | `05:48`, `14:48` | `9 год` / `15 год` | `60 хв` |
| `stats` | `00:03` (у складі rollover) | `24 год` | `2 год` |

Свіжість контуру в `watchdog.yml` (`--check-actions-runs`) визначається як максимум між `status/<contour>.json → last_checked_at` і часом останнього успішного завершення відповідного workflow у GitHub Actions API (Варіант Б: no-op запуски не засмічують `data`, а Watchdog однаково бачить, що крон відпрацював); водночас усі помилки (`error`, `degraded`, `attention`, `stale_rollover`) оцінюються строго за `status/<contour>.json`. Дія: створити/оновити один GitHub Issue на контур (закривати при відновленні). Для стану `source_state == "maintenance"` (технічні/технологічні роботи на `hoe.com.ua`) діє окреме правило: короткі роботи тривалістю до `maintenance_alert_after_minutes` (за замовчуванням `120 хв`) не відкривають Issue; якщо роботи тривають довше — Watchdog створює **один** спільний інформаційний Issue `[source] hoe.com.ua: технічні роботи` (мітка `source-maintenance`) замість окремих Issue на кожен контур і автоматично закриває його після відновлення джерела. Додатково: резервний GitHub `schedule` для самого watchdog та опційний dead-man's-switch (ping `healthchecks.io` після кожного успішного запуску).

---

## 8. Трирівневе зберігання

| Рівень | Шлях | Строк |
|---|---|---|
| Вітрина | `emergency/`, `planned/`, `gpv/`, `display/`, `subqueues/`, `stats/`, `status/` | постійно (`subqueues/changes.json` — 30 днів із pinning останньої хвилі) |
| Контроль | `operational/` | 10 календарних днів (`operational/telemetry/` — 35 днів із захистом попереднього місяця) |
| Архів | `archive/{emergency,planned,gpv}/` | 35 календарних днів (+ захист попереднього незамороженого місяця) |
| Архів `subqueues` | `archive/subqueues/` | 35 днів (мін. 2 останні версії + захист попереднього місяця) |
| Архів `stats` | `archive/stats/`, `archive/stats/weekly/`, `archive/stats/ops/`, `archive/stats/monthly/` | 35 днів / 12 тижнів / 14 місяців (`monthly_completion_grace_days: 7`) |
| Довідники | `reference/` | безстроково |

**Залізне правило:** видалення лише після успішного збору й перевірки цілісності; ніколи під час помилки.

`operational/revisions` і `operational/raw` зберігаються у `.gz` для replay.

---

## 9. Runbook (типові інциденти)

| Симптом | Дія |
|---|---|
| `status=degraded`, `maintenance` | Технічні/технологічні роботи на `hoe.com.ua`; вітрини даних збережено; очікувати завершення робіт (Watchdog відкриє спільний Issue лише якщо роботи тривають > 2 год) |
| `status=error`, `http_error` | Перевірити доступність сайту; дані не втрачені; дочекатися наступного циклу |
| `layout_changed` | Оновити селектори/патерни, додати фікстуру, перезапустити |
| `blocked` (captcha/WAF) | Знизити частоту, перевірити UA, тимчасово зупинити крон, зафіксувати інцидент |
| Rollover не виконався | Будь-який runner самодоганяє; перевірити `rollover.json` |
| Watchdog Issue | Перевірити PAT, зовнішній крон, статуси контурів |
| Нова невідома вулиця | Додати в профіль/`address-rules`/`exclusions` |
| `subqueues-sync` `layout_changed` | Перевірити OOXML-структуру XLSX (новий аркуш/колонки), оновити фікстуру, прогнати `--local-xlsx` |
| `subqueues-sync` `guard_failed` / `exit 2` | Перевірити, що це реальна реформа черг, а не обрізаний файл; після підтвердження — `--accept-mass-change` |
| `subqueues-sync` `blocked`/403 | Зупинити крон, зафіксувати `blocked`, завантажити XLSX вручну в `tmp/subqueues_audit/` і прогнати `--local-xlsx`; **не** обходити WAF |
| `state.json` пошкоджено | Відновити з `registry.json` (`bootstrap_state_from_registry`); якщо неможливо — зупинити публікацію, не перезаписувати вітрини |
| PAT спливає | Ротація токена (див. §10) |

---

## 10. Безпека експлуатації

- Fine-grained PAT: лише `Actions: write` для цього репозиторію.
- Зберігання — у захищених налаштуваннях зовнішнього сервісу кронів.
- Секрети GitHub Actions для вихідних інтеграцій: `PUBLISHER_DISPATCH_TOKEN`, `SVITLOSK2_INGEST_URL`, `SVITLOSK2_INGEST_SECRET` (див. [`docs/11`](11-security-licensing-ethics.md)).
- Ротація кожні 90 днів; відкликання при підозрі.
- Секрети ніколи не комітяться.

---

## 11. Політика комітів і релізів

- Повідомлення коміту: `data: <dataset> <date> <короткий опис>`.
- Реліз контракту — при зміні `schema_version` (див. `docs/07` §10).
