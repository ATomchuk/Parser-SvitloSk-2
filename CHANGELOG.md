# Історія змін (Changelog)

Формат заснований на [Keep a Changelog](https://keepachangelog.com/uk/1.1.0/), а версіонування дотримується [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-11-30

### Додано
- **Довідники та контракти даних:**
  - JSON Schema Draft 2020-12 (`schemas/`), канонічний реєстр термінів (`terminology/terms.yaml`), верифікований профіль 67 населених пунктів громади (`data/reference/community-profile.json`), словники нормалізації та виключень.
- **Спільне ядро та добова ротація:**
  - Інжектований годинник (`Europe/Kyiv`), ввічливий HTTP-транспорт із backoff, XPath-селектори, атомарний запис JSON, канонічний SHA-256 маніфест (`data/manifest.json`) і self-healing `src/runners/run_daily_rollover.py`.
- **Адресні парсери:**
  - Парсер `/shutdown/eventlist`, нормалізатор вулиць і будинків, матчінг ідентичності `event_uid`, контурні runner-и `src/runners/run_emergency.py` і `src/runners/run_planned.py`.
- **ГПВ-двигун (12×48):**
  - Детерміністичний парсер і часовий двигун графіків (`src/core/gpv/grammar.py`, `modes.py`, `engine.py`) та runner-и `src/runners/run_gpv_today.py`, `run_gpv_tomorrow.py`.
- **Операційна автоматизація, моніторинг та інструменти якості:**
  - Віконний watchdog (`src/core/watchdog.py`, `src/runners/run_watchdog.py`), генератор статичної панелі GitHub Pages (`src/core/panel.py`, `src/runners/build_panel.py`), workflow-файли GitHub Actions (`.github/workflows/`) та orphan-гілка `data`.
  - Утиліти [`tools/quality_metrics.py`](tools/quality_metrics.py) і [`tools/replay_day.py`](tools/replay_day.py), приймальний набір `tests/integration/test_acceptance.py` та стандартні файли репозиторію ([`SECURITY.md`](SECURITY.md), [`CONTRIBUTING.md`](CONTRIBUTING.md), [`CHANGELOG.md`](CHANGELOG.md)).
