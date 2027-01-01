# 13. Технічне завдання (ТЗ)

> Актуально · Оновлено: 2027-01-01 · Джерело істини: цей документ для вимог і критеріїв приймання · Зміна скоупу: `ADR-009`, `ADR-011`

Це технічне завдання описує **що** має бути реалізовано і **за якими критеріями приймається**.
Порядок виконання — у [`docs/12-implementation-roadmap.md`](12-implementation-roadmap.md).
Деталі алгоритмів — у `docs/05` (ГПВ), `docs/06` (адреси), `docs/07` (контракти), `docs/08` (операції), `docs/21` (аналітика `stats`).

---

## 1. Загальні відомості

- Мова реалізації: Python 3.12.
- Середовище виконання: GitHub Actions (Ubuntu), без постійного сервера.
- Розклад: зовнішній сервіс кронів (`workflow_dispatch`) + резервний GitHub `schedule`.
- Часовий пояс: `Europe/Kyiv`.
- Репозиторій: відкритий, дані доступні через GitHub Pages / Raw.

## 2. Призначення системи

Перетворювати офіційні публікації `hoe.com.ua` на валідні JSON-набори про:
(1) аварійні знеструмлення, (2) планові знеструмлення, (3) ГПВ (12 підчерг),
(4) ізольований довідник «житлова адреса → підчерга ГПВ» (з офіційного XLSX),
(5) похідну добову/тижневу аналітику відключень — для громади `UA68040390000011141`.

---

## 3. Функціональні вимоги (FR)

| ID | Вимога |
|---|---|
| **FR-01** | HTTP-клієнт із timeout, retry/backoff, підтримкою gzip; розрізняє стани `ok/empty/blocked/layout_changed/http_error`. |
| **FR-02** | Emergency: stateless `POST /shutdown/eventlist`, `TypeId=1`, `RemId=12`, непорожній `DateRange = D … D+1`, `PageNumber`; формує повний зліпок доби та `is_overdue`. |
| **FR-03** | Planned: `POST /shutdown/eventlist`, `TypeId=2`, `DateRange = D … D+7`, пагінація; формує `today`, `tomorrow`, `upcoming`. |
| **FR-04** | Територіальний фільтр за КАТОТТГ; канонізація населеного пункту й старостинського округу. |
| **FR-05** | Застосування `exclusions.json` (regex з межами слів) та `address-rules.json` (`rename`, `move_to_settlement`). |
| **FR-06** | Нормалізація вулиць і будинків; позначка `ambiguous_range` для числових дефісів. |
| **FR-07** | Event Identity Resolution: незмінний `event_uid`, канонічний `event_id`, `previous_ids[]`. |
| **FR-08** | ГПВ: сегментація блоків, формальна граматика, прив'язка дати, 4 режими, `intervals` + `grid_48`, `revisions_summary`. |
| **FR-09** | Два контури ГПВ: «Сьогодні» (зацементоване минуле) і «Завтра» (повне оновлення з 00:00). |
| **FR-10** | Естафета `00:03`: ідемпотентна, з `--date` для backfill, self-healing при пропуску. |
| **FR-11** | Атомарний запис JSON; помилка джерела не перезаписує валідні файли. |
| **FR-12** | Суверенні статуси контурів + `unrecognized-addresses.json`. |
| **FR-13** | `manifest.json` із хешами, `generated_at` і версіями для кожного набору. |
| **FR-14** | Retention: `operational` — 10 днів (`operational/telemetry` — 35 днів), `archive` / `archive/stats` / `archive/subqueues` — 35 днів, `archive/stats/weekly` і `ops` — 12 тижнів, `archive/stats/monthly` — 14 місяців, `subqueues/changes.json` — 30 днів із pinning останньої хвилі, `reference` — безстроково. |
| **FR-15** | Валідація всіх вихідних файлів за JSON Schema (`schemas/`). |
| **FR-16** | Replay: відтворення доби з `operational/raw` і `operational/revisions`. |
| **FR-17** | `subqueues`: офіційний XLSX «Черги на відключення» (Старокостянтинівський РЕМ №12) → `data/subqueues/{tree,registry,changes}.json` + `state.json`; лише `.xlsx`, лише 67 н.п. громади, без домислювання підчерг (`ADR-009`). |
| **FR-18** | `subqueues`-контракт: імутабельний `street_id`, `street_match`, журнал `changes.json` із 30-денним вікном, `state.json`, `subqueues-review.json`/`subqueues-excluded.json`; окремий контур `subqueues-sync` (2 запуски/добу). |
| **FR-19** | `stats`: добова, тижнева, місячна (`stats/monthly`, `data_contract 1.1–1.3`) та операційна (`ops-weekly`) аналітика з наявних архівів, історичних знімків `archive/subqueues/` і телеметрії (включно з `combined` і `by_okruh`), без нових HTTP-запитів; ядро `analytics.py` + `stats_pipeline.py`, єдиний writer — `run_daily_rollover`; специфікація — `docs/21`. |
| **FR-20** | `display`: похідний zero-HTTP канал для табло дисплея (`data/display/{today,tomorrow,summary}.json`, `ADR-011`), що оновлюється in-process перед `refresh_manifest()` без готового UI-форматування (у т.ч. `subqueues.mass_changes` у `display/summary.json`, `data_contract 1.4–1.5`). |

---

## 4. Нефункціональні вимоги (NFR)

| ID | Вимога |
|---|---|
| **NFR-01** | Час одного запуску < 10 с (ціль < 3 с); без браузерів. |
| **NFR-02** | Стек: Python 3.12 (`uv`), stdlib + `requests` + `lxml` + `PyYAML` + `tzdata`; піновані версії. |
| **NFR-03** | Детермінованість: однаковий вхід → однаковий вихід. |
| **NFR-04** | Відмовостійкість: жодна помилка джерела не руйнує дані. |
| **NFR-05** | Політесність: User-Agent із контактом, backoff, повага до `robots.txt`. |
| **NFR-06** | Безпека: fine-grained PAT (`Actions: write` лише на репо), без секретів у репо, ротація 90 днів. |
| **NFR-07** | Ліцензії: атрибуція OSM (ODbL), НАІС, КАТОТТГ; дисклеймер «дані як є». |
| **NFR-08** | Контракт для споживача: `manifest.json`, політика версій, рекомендації кешування. |
| **NFR-09** | Git-гігієна: код у `main`, бойові дані у гілці `data`, коміти лише за реальної зміни даних; `runs/*.jsonl` — у GitHub Actions Artifacts. |
| **NFR-10** | Єдина `concurrency.group: data-branch` для всіх записів у гілку `data`; окремий `panel.yml` для Pages не частіше 1 разу на 15–30 хв. |
| **NFR-11** | Термінологія — за `terminology/terms.yaml`; `term_lint` у CI; ID не перекладаються. |
| **NFR-12** | `subqueues`-fetch: discovery посилання на XLSX щоразу (старі файли → 404), `ETag`/`Last-Modified` + `304`, `urllib.parse.quote` для кириличного шляху, ≤ 2 GET/запуск, `--local-xlsx` fallback; **без** CAPTCHA/WAF-обходу. |
| **NFR-13** | OOXML без `openpyxl`: лише `zipfile + lxml` з `resolve_entities=False`, `no_network=True`; ліміти zip-bomb (≤ 8 МБ / ≤ 40 МБ / ≤ 500 записів); HTML/`.xls`/`.ods` → `layout_changed`. |

---

## 5. Вимоги до даних і контрактів

- Формат — власний, `schema_version: "1.0"`; без сумісності зі старим SvitloSk.
- Єдині enum-и та матриця полів — `docs/07`.
- `last_checked_at` — лише в `data/status/*`; у `manifest.json` — `generated_at`; у файлах даних тільки `generated_at`.
- Дата зрізу — поле `date` (уніфіковано для адрес і ГПВ); `slice = today|tomorrow|upcoming`.
- `grid_48` — рівно 48 символів `[01]`; `intervals` похідні від `grid_48`.
- `sha256` у маніфесті — від канонічного JSON (`sort_keys`, UTF-8, без пробілів), не від файлу з відступами.

## 6. Вимоги до операцій

- 7 діючих контурів у production: `emergency`, `planned`, `gpv-today`, `gpv-tomorrow`, `rollover`, `subqueues-sync` і `stats`; watchdog — окремо; розклад — `docs/08`.
- Self-healing ротація; watchdog з порогами свіжості.
- Свіжість панелі — через Pages artifact deploy, без коміту кожного запуску.
- Ротація PAT; резервний GitHub `schedule`.

## 7. Вимоги до тестування

- `pytest`; фікстури реальних знімків (`tests/fixtures/`).
- Валідація вихідних файлів за JSON Schema в CI.
- Property-тести: `intervals ↔ grid_48`; композиція `base + delta`; ідемпотентність rollover; Event Identity.
- Replay-тести на історичних даних.

## 8. Вимоги до безпеки та ліцензій

- Жодних секретів у репозиторії; PAT лише у зовнішньому сервісі кронів.
- Атрибуція джерел; дисклеймер; відсутність персональних даних.

---

## 9. Критерії приймання (acceptance)

1. Жодних суперечностей між документами; усі приклади валідні за схемами.
2. 100% відсікання чужих громад на фікстурах.
3. ГПВ: усі історичні приклади розбираються; `grid_48` завжди 48 символів.
4. Збій сайту зберігає чинні файли; фіксується `status=error`.
5. Rollover ідемпотентний; пропущена доба відновлюється.
6. Watchdog створює Issue при застаріванні.
7. Панель свіжа без коміт-шуму.
8. `manifest.json` відповідає фактичним хешам файлів.
9. Терміни в документації та enum-и в схемах відповідають `terminology/terms.yaml`.

> **Стан на 2026-12-03:** критерій 1 («жодних суперечностей між документами») перевірено в межах Етапу 0.8 ([docs/19](19-core-docs-transformation.md), W5); решта критеріїв — чинні для реалізації.

---

## 10. Обмеження та припущення

- Першоджерело може змінювати верстку → потрібна детекція `layout_changed`.
- POST може вимагати cookie/CSRF/WAF → обов'язковий Spike (Етап 0).
- Офіційний XLSX «Черги на відключення» дозволений **лише** як джерело ізольованого довідника `subqueues` v1 (`ADR-009`); `.xls`/`.ods`/PDF не парсяться; власний пошуковий UI/API та живий API-верифікатор — поза v1.

## 11. Результати Фази B (не створюються зараз)

`src/core/*`, `src/runners/*`, `tools/profile_builder/*`, `tests/*`, `.github/workflows/*`,
`config.yaml`, `requirements.txt` — створюються на Етапах 0–7 окремим затвердженням.
