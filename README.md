# Parser-SvitloSk 2

[![CI](https://github.com/ATomchuk/Parser-SvitloSk-2/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ATomchuk/Parser-SvitloSk-2/actions/workflows/ci.yml)

> Стан: production (7 контурів + `subqueues` + `stats` + `display`, `data_contract 1.5`, Хвилі 1–3) · Оновлено: 2027-01-01 · Python 3.12 · GitHub Actions · GitHub Pages · Беклог: [`docs/20`](docs/20-modernization-analysis-and-optimization.md)

Незалежний відкритий комплекс із **трьох мережевих парсерів**, ізольованого довідника адрес і похідної аналітики, що перетворює офіційні публікації
АТ «Хмельницькобленерго» на чисті, структуровані JSON-дані про електропостачання у
**Старокостянтинівській міській територіальній громаді** (1 місто + 22 старостинські округи + 66 сіл = 67 н.п.).

Проєкт створено як надійне джерело структурованих даних для веб-застосунку **SvitloSk**,
але він є **повністю самостійним**: формує універсальні, задокументовані JSON-файли для будь-якого громадського сервісу.

- **Жива панель моніторингу:** https://atomchuk.github.io/Parser-SvitloSk-2/status/
- **Маніфест даних (`manifest.json`):** https://atomchuk.github.io/Parser-SvitloSk-2/data/manifest.json
- **Гілки репозиторію:** `main` — код, схеми, довідники `data/reference/`, тести та документація; `data` — автоматично оновлювані JSON-зрізи, статуси, сирі захоплення й архіви (для споживачів див. [`docs/10-consumer-guide.md`](docs/10-consumer-guide.md) та [`docs/07-data-contracts.md`](docs/07-data-contracts.md)).

---

## Модулі даних і виконавчі контури

| Модуль | Що збирає / обчислює | Вихід |
|---|---|---|
| **Аварійні знеструмлення** | адреси громади (аварії) | `data/emergency/{today,tomorrow}.json` |
| **Планові знеструмлення** | адреси громади (ремонти) | `data/planned/{today,tomorrow,upcoming}.json` |
| **ГПВ** | текстові повідомлення, 12 підчерг, без адрес | `data/gpv/{today,tomorrow}.json` |
| **Довідник підчерг** | офіційний XLSX «Черги на відключення» → житлова адреса → підчерга | `data/subqueues/{tree,registry,changes}.json` |
| **Аналітика** | похідні добові/тижневі/місячні та операційні зведення, без нових HTTP | `data/stats/{daily,weekly,monthly,ops-weekly}.json` |
| **Канал дисплея** | легкі структуровані зрізи для табло SvitloSk (без номерів будинків), без нових HTTP | `data/display/{today,tomorrow,summary}.json` |

Контури виконання (окремі зовнішні крони):

1. **Emergency** — `06:02–23:02` кожні 30 хв + нічні перевірки (`01:02`, `04:02`).
2. **Planned** — 4 рази на добу (`06:20`, `11:20`, `16:20`, `21:20`; повний конвеєр `upcoming → tomorrow → today`).
3. **ГПВ — Сьогодні** — `01:05`, `06:05`, далі о `:05`/`:35` до `22:35`.
4. **ГПВ — Завтра** — `19:38`, далі `20:08–23:38` кожні 15 хв (зсув `:08/:23/:38/:53` без колізій).
5. **`subqueues-sync`** — `05:48` / `14:48`, довідник адрес із XLSX.
6. **`stats`** — у складі `run_daily_rollover` о `00:03`.

Плюс **естафета доби** (`00:03`): ротація `tomorrow → today`, архів, `upcoming → tomorrow`, очищення `10/35` днів (місячні архіви `stats/monthly` — `14` міс.).

```mermaid
flowchart LR
  S1["Аварійні"] --> C1["run_emergency"]
  S2["Планові"] --> C2["run_planned"]
  S3["ГПВ: сторінка + новина"] --> C3["run_gpv_today"]
  S3 --> C4["run_gpv_tomorrow"]
  S4["XLSX «Черги на відключення»"] --> C5["run_subqueues_sync"]
  C1 --> O1["emergency/*"]
  C2 --> O2["planned/*"]
  C3 --> O3["gpv/today"]
  C4 --> O4["gpv/tomorrow"]
  C5 --> O5["subqueues/*"]
  C1 & C2 & C3 & C4 --> R["run_daily_rollover 00:03"]
  R --> AR["archive/*"]
  AR & O5 --> ST["stats/*"]
```

---

## Ключові принципи

- **Лише офіційне першоджерело** з фіксацією часу перевірки та цитати джерела.
- **Точний профіль громади**: фільтр за КАТОТТГ, словник перейменувань вулиць, чорний список.
- **Збій сайту ≠ «відключень немає»**: помилка джерела ніколи не очищує валідні JSON.
- **Повний «зліпок доби»**: події не зникають з `today.json` до 24:00, лише змінюється `state`.
- **Зацементоване минуле**: денні оновлення ГПВ не чіпають уже прожиті капсули.
- **Економність**: легкі HTTP-запити, без браузерів і платних сервісів.
- **Ізольований довідник**: проєкт веде окремий довідник «адреса → підчерга» з офіційного XLSX, але **не** додає адресного мапінгу у зрізи `emergency`/`planned`/`gpv` і **не** створює дописів для соцмереж.

---

## Документація

| Документ | Зміст |
|---|---|
| [`docs/00-glossary-and-concepts.md`](docs/00-glossary-and-concepts.md) | Глосарій і базові поняття |
| [`docs/01-charter-and-scope.md`](docs/01-charter-and-scope.md) | Паспорт, межі, критерії якості |
| [`docs/02-source-analysis.md`](docs/02-source-analysis.md) | Дос'є першоджерела (перевірено наживо) |
| [`docs/03-community-profile.md`](docs/03-community-profile.md) | Профіль громади та верифікація |
| [`docs/04-address-editorial-rules.md`](docs/04-address-editorial-rules.md) | Нормалізація адрес і виключення |
| [`docs/05-gpv-specification.md`](docs/05-gpv-specification.md) | Специфікація ГПВ (12 підчерг) |
| [`docs/06-outages-specification.md`](docs/06-outages-specification.md) | Специфікація аварійних і планових |
| [`docs/07-data-contracts.md`](docs/07-data-contracts.md) | Контракти даних і каталог файлів |
| [`docs/08-scheduling-and-operations.md`](docs/08-scheduling-and-operations.md) | Крони, concurrency, rollover, retention |
| [`docs/09-testing-and-quality.md`](docs/09-testing-and-quality.md) | Тестування та контроль якості |
| [`docs/10-consumer-guide.md`](docs/10-consumer-guide.md) | Як читати дані (для SvitloSk) |
| [`docs/11-security-licensing-ethics.md`](docs/11-security-licensing-ethics.md) | Безпека, ліцензії, етика |
| [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md) | Порядок робіт і структура коду |
| [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md) | Вимоги й критерії приймання |
| [`docs/14-terminology.md`](docs/14-terminology.md) | Термінологія та правила найменування |
| [`docs/17-modernization-plan.md`](docs/17-modernization-plan.md) | Майстер-план модернізації (`subqueues`, `stats`) |
| [`docs/18-subqueues-readiness-review.md`](docs/18-subqueues-readiness-review.md) | Ревізія готовності до реалізації |
| [`docs/19-core-docs-transformation.md`](docs/19-core-docs-transformation.md) | План трансформації документації |
| [`docs/20-modernization-analysis-and-optimization.md`](docs/20-modernization-analysis-and-optimization.md) | Аналіз модернізації та беклог оптимізації |
| [`docs/21-stats-specification.md`](docs/21-stats-specification.md) | Специфікація модуля аналітики (`stats`) |
| [`docs/README.md`](docs/README.md) | Індекс усієї документації |
| [`docs/en/README.md`](docs/en/README.md) | Англомовний інформативний шар (пілот B1; uk — джерело) |
| [`schemas/`](schemas/) | 20 нормативних JSON Schema Draft 2020-12 |
| [`terminology/`](terminology/) | Машинний реєстр термінів (`terms.yaml`) і правила найменування |

> Внутрішні документи (`docs/15`, `docs/16` — архівні оцінки; `local-inspector/` — локальний пакет інспектора) у публічному репозиторії не публікуються (див. [`.gitignore`](.gitignore)); решта документації, включно з `AGENTS.md` та `.agents/skills/`, доступна публічно.

---

## Швидкий старт

```bash
uv sync --extra dev
uv run python -m src.runners.run_daily_rollover --config config.yaml --data-dir data
uv run python -m src.runners.run_emergency --config config.yaml --data-dir data
uv run python -m src.runners.run_planned --config config.yaml --data-dir data
uv run python -m src.runners.run_gpv_today --config config.yaml --data-dir data
uv run python -m src.runners.run_gpv_tomorrow --config config.yaml --data-dir data
uv run python -m src.runners.run_subqueues_sync --config config.yaml --data-dir data
uv run python -m src.runners.run_display --data-dir data
uv run python tools/quality_metrics.py --data-dir data
uv run python tools/schedule_advisor.py --data-dir data
```

Див. також [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md), [`CHANGELOG.md`](CHANGELOG.md), [`NOTICE`](NOTICE) і [`SOURCES.md`](SOURCES.md).

---

## Поточний статус

Система працює в автономному production-режимі з усіма **7 контурами** (`emergency`, `planned`, `gpv-today`, `gpv-tomorrow`, `subqueues-sync`, `rollover`, `stats`):
спільне ядро й ідемпотентний `run_daily_rollover`, адресні парсери (`run_emergency`, `run_planned`),
ГПВ-двигун 12×48 (`run_gpv_today`, `run_gpv_tomorrow`) із кешем URL новин і умовним GET `304`,
синхронізатор довідника підчерг із XLSX (`run_subqueues_sync`), похідна аналітика (`stats`),
віконний `watchdog` із перевіркою свіжості через GitHub Actions API (`--check-actions-runs`),
дедупліковані `schedule`-запуски, quiet no-op коміти (`--quiet-noop`), умовний деплой панелі GitHub Pages (`panel.yml`) та утиліти перевірки якості, replay і аналізу кронів
(`tools/quality_metrics.py`, `tools/replay_day.py`, `tools/schedule_advisor.py`).

Модулі `subqueues` (у т.ч. `summary.mass_changes` і мініфікація вітрин на Pages для PWA, `data_contract 1.5`), `stats` (`daily`, `weekly`, `monthly`, `ops-weekly`, `data_contract 1.1–1.3`), канал дисплея `data/display/` (`ADR-011`, `data_contract 1.4–1.5`), офлайн-звірка вулиць `tools/street_verifier/` та P0/P1 + Хвилі 1–3 оптимізації реалізовані; беклог v2 відстежується в [`docs/20`](docs/20-modernization-analysis-and-optimization.md) та [`docs/12`](docs/12-implementation-roadmap.md).
