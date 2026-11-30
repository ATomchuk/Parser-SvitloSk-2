# Parser-SvitloSk 2

> Статус: v1.0.0 (реалізовано Етапи 0–7) · Оновлено: 2026-11-30 · Джерело істини: `schemas/` + `terminology/` + `docs/`

Незалежний відкритий комплекс із **трьох парсерів**, що перетворює офіційні публікації
АТ «Хмельницькобленерго» на чисті, версіоновані JSON-дані про електропостачання у
**Старокостянтинівській міській територіальній громаді** (1 місто + 22 старостинські округи + 66 сіл = 67 н.п.).

Проєкт створюється насамперед як надійне джерело структурованих даних для майбутньої версії
веб-застосунку **SvitloSk**, але є **повністю самостійним**: формує універсальні, задокументовані
JSON-файли у відкритому репозиторії, придатні для будь-якого громадського сервісу.

---

## Три предметні парсери, чотири виконавчі контури

| Парсер | Що збирає | Вихід |
|---|---|---|
| **Аварійні знеструмлення** | адреси громади (аварії) | `data/emergency/{today,tomorrow}.json` |
| **Планові знеструмлення** | адреси громади (ремонти) | `data/planned/{today,tomorrow,upcoming}.json` |
| **ГПВ** | текстові повідомлення, 12 підчерг, без адрес | `data/gpv/{today,tomorrow}.json` |

Контури виконання (окремі зовнішні крони):

1. **Emergency** — кожні 30 хв удень + нічні перевірки.
2. **Planned** — 4 рази на добу (повний конвеєр `upcoming → tomorrow → today`).
3. **ГПВ — Сьогодні** — 01:05, 06:05, далі о `:05`/`:35` до 22:35.
4. **ГПВ — Завтра** — 18:00–19:30 (кожні 30 хв), 19:45–23:55 (кожні 15 хв).

Плюс **естафета доби** (`00:03`): ротація `tomorrow → today`, архів, `upcoming → tomorrow`, очищення 10/30 днів.

```mermaid
flowchart LR
  S1["Аварійні"] --> C1["run_emergency"]
  S2["Планові"] --> C2["run_planned"]
  S3["ГПВ: сторінка + новина"] --> C3["run_gpv_today"]
  S3 --> C4["run_gpv_tomorrow"]
  C1 --> O1["emergency/*"]
  C2 --> O2["planned/*"]
  C3 --> O3["gpv/today"]
  C4 --> O4["gpv/tomorrow"]
  C1 & C2 & C3 & C4 --> R["run_daily_rollover 00:03"]
  R --> AR["archive/*"]
```

---

## Ключові принципи

- **Лише офіційне першоджерело** з фіксацією часу перевірки та цитати джерела.
- **Точний профіль громади**: фільтр за КАТОТТГ, словник перейменувань вулиць, чорний список.
- **Збій сайту ≠ «відключень немає»**: помилка джерела ніколи не очищує валідні JSON.
- **Повний «зліпок доби»**: події не зникають з `today.json` до 24:00, лише змінюється `state`.
- **Зацементоване минуле**: денні оновлення ГПВ не чіпають уже прожиті капсули.
- **Економність**: легкі HTTP-запити, без браузерів і платних сервісів.
- **Чітка межа**: проєкт **не** веде базу «адреса → підчерга» і **не** створює дописів для соцмереж.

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
| [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md) | План реалізації (етапи 0–7) |
| [`docs/13-technical-requirements.md`](docs/13-technical-requirements.md) | Технічне завдання (ТЗ) |
| [`docs/14-terminology.md`](docs/14-terminology.md) | Термінологія та правила найменування |
| [`docs/15-readiness-assessment.md`](docs/15-readiness-assessment.md) | Готовність до реалізації: зауваження та пропозиції |
| [`docs/16-implementation-review.md`](docs/16-implementation-review.md) | Ревізія реалізації та узгодження контрактів |
| [`schemas/`](schemas/) | Нормативні JSON Schema контрактів (8 файлів) |
| [`terminology/`](terminology/) | Машинний реєстр термінів (`terms.yaml`) і правила найменування |

---

## Швидкий старт

```bash
uv sync --extra dev
python -m src.runners.run_daily_rollover --config config.yaml --data-dir data
python -m src.runners.run_emergency --config config.yaml --data-dir data
python -m src.runners.run_planned --config config.yaml --data-dir data
python -m src.runners.run_gpv_today --config config.yaml --data-dir data
python -m src.runners.run_gpv_tomorrow --config config.yaml --data-dir data
python tools/quality_metrics.py --data-dir data
```

Див. також [`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md), [`CHANGELOG.md`](CHANGELOG.md), [`NOTICE`](NOTICE) і [`SOURCES.md`](SOURCES.md).

---

## Поточний статус

Усі етапи плану реалізації (**Етапи 0–7**) виконано та покрито автоматичними тестами й приймальним набором:
спільне ядро й `run_daily_rollover`, адресні парсери (`run_emergency`, `run_planned`),
ГПВ-двигун 12×48 (`run_gpv_today`, `run_gpv_tomorrow`), віконний `watchdog`, статична панель GitHub Pages,
інструменти `tools/quality_metrics.py` та `tools/replay_day.py`.
Деталі див. у [`docs/12-implementation-roadmap.md`](docs/12-implementation-roadmap.md).
