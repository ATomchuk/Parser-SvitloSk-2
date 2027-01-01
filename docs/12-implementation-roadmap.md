# 12. План реалізації (Фаза B)

> Актуально (реалізовано Етапи 0–7, Етапи 1–5 `docs/17`, P0/P1, Хвилі 1–3 `docs/20`, `street-verify`, `stats/monthly`, `data/display/` і `mass_changes`) · Оновлено: 2027-01-01 · Джерело істини: цей документ для порядку робіт і структури коду · Беклог: [`docs/20`](20-modernization-analysis-and-optimization.md)

Порядок виконання після затвердження документації. **Фаза A (docs + schemas), етап A.5 (термінологія) та всі Етапи 0–7 виконані.**

---

## 1. Огляд етапів

| Етап | Зміст | Оцінка | Залежність | Стан |
|---|---|---|---|---|
| 0 | Source Spike | 1–2 дн | — | виконано |
| 1 | Контракти, конфіг, CI-каркас | 2 дн | 0 | виконано |
| 2 | Довідники й нормалізатор | 4–6 дн | 1 | виконано |
| 3 | Спільне ядро й rollover (`clock`, `config`, `http`, `html`, `storage`, `status`, `rollover`) | 3–4 дн | 2 | виконано |
| 3.5 | Ревізія й вирівнювання (rollover `.json`, `grid_48`, XPath-селектори, `manifest.path`, docs) | 0.5 дн | 3 | виконано |
| 4 | Адресні парсери (`eventlist`, `identity`, `run_emergency`, `run_planned`) | 4–6 дн | 3.5 | виконано |
| 5 | ГПВ-двигун (`src/core/gpv/`) + два контури (`run_gpv_today`, `run_gpv_tomorrow`) | 5–7 дн | 3.5 | виконано |
| 6 | Операції (workflows, гілка `data`, watchdog, Pages-панель) | 3 дн | 4, 5 | виконано |
| 7 | Hardening, службові файли й приймання | 2–3 дн | 6 | виконано |

Етапи 4 і 5 незалежні після 3.5; стартуємо з **Етапу 4 (Адресні парсери)**, оскільки вже маємо живий знімок 112 подій РЕМ №12 та верифікований профіль 67 н.п., а паралельно/на Етапі 5 наповнюємо `tests/fixtures/gpv/`.

Зафіксовані архітектурні рішення структури (`docs/16` §7):
- Runner-и лишаються самодостатніми скриптами з `argparse` без окремого `cli.py`.
- ADR-рішення зберігаються консолідовано у [`docs/adr/0001-architecture-and-owner-decisions.md`](adr/0001-architecture-and-owner-decisions.md) (ADR-001…011; ADR-009 — ізольований довідник `subqueues` і похідний `stats`; ADR-010 — мовна політика, див. `docs/17`; ADR-011 — похідний канал дисплея `data/display/`).
- Службові документи репозиторію (`SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`) додаються на Етапі 7 (Hardening).
- `docs/12` є єдиним актуальним джерелом структури коду (архівний скелет у `docs/15` §5.2 не є нормативним).

> Етап A.5 (реєстр термінології, `docs/14`, правила найменування) виконано до Етапу 0.
> Він не входить у таблицю етапів реалізації, але є передумовою для `term_lint` на Етапі 1.

---

## 2. Етап 0 — Source Spike (виконано повністю 2026-11-29)

**Задачі:** POST-перевірка форм; cookie/CSRF/WAF; зняти стани `not_selected`/`table`/пагінація;
перевірити мульти-н.п.; зафіксувати формати ГПВ/новин; зберегти сирі фікстури з метаданими.

**Результат:** оновлений [`docs/02-source-analysis.md`](02-source-analysis.md), 10 унікальних сирих фікстур у `tests/fixtures/raw/`,
фінальний вердикт **GO** підтверджено як локально, так і на GitHub Actions `ubuntu-latest` runner (`Run #46281234003`).

---

## 3. Етап 1 — Контракти, конфіг, CI-каркас (виконано 2026-11-29)

**Задачі:** `config.yaml` (`rem_id`, `community_id`, `timezone`, горизонт `D+7`, пороги, селектори);
піновані залежності (`pyproject.toml`, `uv.lock`, `requirements.txt`); `src/core/manifest.py`;
каркас `tests/`; `.github/workflows/ci.yml` (`ruff`, `mypy`, `pytest`, `validate_schemas.py`, `term_lint.py`, `term_render.py --check`, `check_links.py`).

**Критерій:** приклади з `docs/07` і `docs/03` проходять схеми; CI зелений.

---

## 4. Етап 2 — Довідники й нормалізатор (виконано 2026-11-29)

**Задачі:** `tools/profile_builder/build_profile.py` (КАТОТТГ, НАІС, міськрада, OSM-полігони без збереження геометрії, РЕМ);
`community-profile.json` (усі 67 н.п., 889 вулиць); `address-rules.json`; `exclusions.json`; `SOURCES.md`;
`src/core/community.py`; `src/core/normalize.py`.

**Критерій:** 100% відсікання чужих громад; тести замін/нормалізації; 0 геометрії в профілі.

---

## 5. Етап 3 і 3.5 — Спільне ядро, rollover та ревізія (виконано 2026-11-29)

**Задачі:** `src/core/clock.py`; `src/core/config.py`; `src/core/http.py` (timeout/retry/`Retry-After`/детект блокувань/класифікація `eventlist`);
`src/core/html.py` (очищення тексту, `split_by_hr`, `select_elements` через XPath без `cssselect`);
`src/core/storage.py` (атомарний запис, `.json` архів, `.gz` для `operational/*`, `refresh_manifest`);
`src/core/status.py` (суверенні файли статусів, `unrecognized-addresses.json`);
`src/core/rollover.py` + `src/runners/run_daily_rollover.py` (ідемпотентний, self-healing, `--date`, `ensure_rollover()`, `grid_48 = "1"*48`, `emergency/tomorrow` `status="ok"`).

**Критерій:** збій сайту не руйнує дані; повторна ротація ідемпотентна; усі схеми й CI зелені.

---

## 6. Етап 4 — Адресні парсери (Emergency + Planned)

**Задачі:** `src/core/eventlist.py` (розбір таблиці `POST /shutdown/eventlist` із обов'язковим непорожнім `DateRange` для обох `TypeId`, пагінація, дедуплікація, `unrecognized-addresses.json`, `operational/raw/*.html.gz`);
`src/core/identity.py` (Event Identity Resolution за ADR-003: `event_uid`, `event_id`, `previous_ids[]`, `group_id` для мульти-н.п., обчислення `is_overdue` за ADR-005 і журналу `changes[]`);
`src/runners/run_emergency.py` (зліпок доби, `is_overdue`, `restored`/`completed`);
`src/runners/run_planned.py` (`today`/`tomorrow`/`upcoming`, горизонт `D..D+7`);
golden та integration тести на живій фікстурі РЕМ №12 (`112` подій), property-тести identity і replay.

**Критерій:** живі прогони на фікстурах дають лише громаду `UA68040390000011141`; 100% вихідних JSON валідні за `address-slice.schema.json`.

---

## 7. Етап 5 — ГПВ-двигун + два контури

**Задачі:** зібрати еталонний корпус фікстур `tests/fixtures/gpv/` і `tests/fixtures/news/` за чеклістом `docs/09` §3 (сирі приклади + архів/новини `hoe.com.ua` за наявності + синтетичні крайові випадки);
пакет `src/core/gpv/` (`grammar.py`, `modes.py`, `engine.py` — сегментація, формальна граматика, `bind_date`, 4 режими, інваріанти `grid_48 = 48`);
`src/runners/run_gpv_today.py`; `src/runners/run_gpv_tomorrow.py`; `revisions_summary`;
property-тести (`intervals ↔ grid_48`, `base + delta`, зацементоване минуле), golden-тест просування ГПВ-доби з ненульовим `revision` і replay із `operational/raw` / `revisions`.

**Критерій:** усі фікстури ГПВ із `tests/fixtures/gpv/` і живі знімки розбираються без помилок; усі виходи валідні за `gpv-slice.schema.json`.

---

## 8. Етап 6 — Операції (виконано 2026-11-30; ручний фініш GitHub Pages + PAT/крону власником)

**Задачі:** ініціалізовано orphan-гілку **`data`** із базовою вітриною;
додано workflows: `daily-rollover.yml`, `gpv-today.yml`, `gpv-tomorrow.yml`, `emergency.yml`, `planned.yml`, `watchdog.yml`, `panel.yml`;
єдина `concurrency.group: data-branch` для записів у гілку `data` і `concurrency: pages` для `panel.yml`;
`src/core/watchdog.py` + `src/runners/run_watchdog.py`; `src/core/panel.py` + `src/runners/build_panel.py` (генератор панелі `status/index.html` без коміту в git);
у налаштуваннях репозиторію власнику лишається увімкнути Pages = `GitHub Actions`, створити fine-grained PAT (`Actions: write`) і підключити `cron-job.org` (`Europe/Kyiv`).

**Критерій:** автономна робота; свіжа панель на Pages без коміт-шуму; watchdog створює й закриває Issue.

---

## 9. Етап 7 — Hardening і приймання

**Задачі:** `tools/replay_day.py`, `tools/quality_metrics.py` (`% unparsed`, `% unverified`, `is_overdue` ratio, звірка `manifest.json`),
контрактні та приймальні тести (`tests/integration/test_acceptance.py`), перевірка `NOTICE` / `SOURCES.md`, додавання службових файлів репозиторію (`SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`), оновлення `README.md`, фінальний прогін критеріїв приймання з `docs/13` §9.

**Критерій:** усі 9 критеріїв приймання виконані (статус: **виконано**).

---

## 10. Ризики

| Ризик | Пом'якшення |
|---|---|
| POST заблоковано | Spike пройдено (GO), fallback (`/shutdown/queue`, архів) |
| Зміна верстки | `layout_changed`, фікстури, алерт |
| Неоднозначні дати ГПВ | `unparsed_notice`, звірка з новиною, replay |
| Дублі/втрати подій | Event Identity Resolution |
| Пропущений rollover | self-healing (`ensure_rollover()`) |
| PAT/крон | watchdog + резервний `schedule` |

---

## 11. Changelog

| Версія | Дата | Зміни |
|---|---|---|
| 1.0 | 2026-11-28 | Початкова специфікація, ТЗ, план, схеми |
| 1.0+A.5 | 2026-11-29 | Реєстр термінології, правила найменування, `docs/14`; усунено дрейф назв |
| 1.0+assessment | 2026-11-29 | Оцінка готовності, блокери та пропозиції — `docs/15` |
| 1.1 | 2026-11-29 | Ревізія після Етапу 3 (Етап 3.5): виправлення rollover, XPath-селектори без `cssselect`, чистий `.json` архів, порядок **Етап 4 (Адресні) → Етап 5 (ГПВ)** |
| 1.1+review | 2026-11-30 | Закрито D-1 (`manifest.path`), зафіксовано структуру `identity.py` + `gpv/` + окремі runner-и + консолідований ADR + службові файли на Етапі 7 (`docs/16`) |
| 1.2 | 2026-11-30 | Виконано Етапи 4 (адресні), 5 (ГПВ) і 6 (7 workflows, `watchdog.py`, `panel.py`, orphan-гілка `data`) |
| 1.3 | 2026-11-30 | Виконано Етап 7 (`quality_metrics.py`, `replay_day.py`, `SECURITY.md`, `CONTRIBUTING.md`, `CHANGELOG.md`, `test_acceptance.py`, `README.md` v1.0.0) |
| 1.4 | 2026-12-02 | Додано `ADR-009` і скоуп `subqueues`/`stats`; Етап 0.8 (перегляд основної документації) і Етапи 1–5 — у `docs/17`; ревізія — `docs/18`; план трансформації документації — `docs/19` |
| 1.5 | 2026-12-03 | **Етап 0.8 завершено** (хвилі W0–W5 за `docs/19`): `ADR-009`/`ADR-010`, узгоджений скоуп, терміни/валідатор, операції/DoD, двомовний каркас (en-пілот) |
| 1.6 | 2026-12-07 | **Етапи 1–5 (`subqueues`, `stats`), P0/P1 і Хвилі 1–2 виконано** у production: `src/core/analytics.py`, `src/core/stats_pipeline.py`, `subqueues-sync`, `combined` + `by_okruh`, специфікація [`docs/21`](21-stats-specification.md) |
| 1.7 | 2026-12-25 | **Хвиля 3, `street-verify`, `stats/monthly` (`1.1–1.3`) і `data/display/` (`ADR-011`, `1.4`) виконано**: `ops-weekly.json`, `unmatched_by_street`, розведення `gpv-tomorrow`, [`tools/street_verifier/`](../tools/street_verifier/__main__.py), місячна аналітика з чернетками/бекфілом, `gpv.houses_by_subqueue`, `gpv.days[].hours_by_subqueue`, похідний канал `data/display/{today,tomorrow,summary}.json` (`streets: [{name, houses_count}]`, `yesterday.max_outage_hours`, `top_settlement`) |
| 1.8 | 2027-01-01 | **`data_contract 1.5` (`mass_changes` і доставка в PWA через Pages) виконано**: формалізовано й автоматично заповнюється `summary.mass_changes` у `subqueues/changes.json` та опціональне `subqueues.mass_changes` у `display/summary.json`, перерахунок при `prune_subqueues_history()`, мініфікація `subqueues/changes.json` у Pages-артефакті, банер масових змін у панелі та `local-inspector` |

---

## 12. Подальші роботи (беклог v2)

Базова ітерація (Етапи 0–7), Етапи 1–5 плану [`docs/17`](17-modernization-plan.md), P0/P1 + Хвилі 1–3 [`docs/20`](20-modernization-analysis-and-optimization.md), якість адрес `AQ-1..7` / `street-verify` ([`docs/22`](22-subqueues-address-quality-and-street-verification.md)), `stats/monthly`, канал дисплея `data/display/` та вкладки `subqueues`/`stats` і багатосегментні архіви в `local-inspector` (поза публічним репо) **реалізовані**. У беклозі лишаються:

1. **`subqueues-verify` (v2)** — живий API-верифікатор підчерг (окреме дослідження й затвердження).
2. **Двомовний шар документації (`docs/en/`, етап B2)** — повний переклад нормативних документів через `po4a`.
