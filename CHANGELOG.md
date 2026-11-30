# Історія змін (Changelog)

Формат заснований на [Keep a Changelog](https://keepachangelog.com/uk/1.1.0/), а версіонування дотримується [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-11-30

### Додано
- **Етап 7 — Hardening, інструменти аналізу та приймання:**
  - `tools/quality_metrics.py` — розрахунок метрик якості (`is_overdue` ratio, `% unverified`, `% unparsed`, перевірка `manifest.json` канонічного SHA-256) і Markdown-звіт.
  - `tools/replay_day.py` — детерміністична реконструкція добового ГПВ-зрізу (`today` / `tomorrow`) із сирих `.html` / `.html.gz` захоплень.
  - Стандартні файли репозиторію: [`SECURITY.md`](SECURITY.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CHANGELOG.md`](CHANGELOG.md).
  - Приймальний тестовий набір `tests/integration/test_acceptance.py` за всіма 9 критеріями [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md) §9.
- **Етап 6 — Операційна автоматизація та вітрина:**
  - Віконний watchdog (`src/core/watchdog.py`, `src/runners/run_watchdog.py`) для моніторингу застарівання та відкриття/закриття GitHub Issues.
  - Генератор статичної панелі статусу для GitHub Pages (`src/core/panel.py`, `src/runners/build_panel.py`).
  - Сім workflow-файлів GitHub Actions (`.github/workflows/daily-rollover.yml`, `emergency.yml`, `planned.yml`, `gpv-today.yml`, `gpv-tomorrow.yml`, `watchdog.yml`, `panel.yml`) та orphan-гілка `data`.
- **Етап 5 — ГПВ-двигун (12×48):**
  - Детерміністичний парсер і часовий двигун графіків (`src/core/gpv/grammar.py`, `modes.py`, `engine.py`) і контурні runner-и `src/runners/run_gpv_today.py`, `run_gpv_tomorrow.py`.
- **Етап 4 — Адресні парсери:**
  - Парсер `/shutdown/eventlist`, нормалізатор адрес, матчінг ідентичності `event_uid` і контури `src/runners/run_emergency.py`, `src/runners/run_planned.py`.
- **Етапи 0–3.5 — Довідники, ядро та специфікація:**
  - Контракти JSON Schema Draft 2020-12 (`schemas/`), реєстр термінів (`terminology/terms.yaml`), довідник 67 населених пунктів (`data/reference/community-profile.json`), спільне ядро `src/core/` і `src/runners/run_daily_rollover.py`.
