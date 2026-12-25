# Документи проєкту Parser-SvitloSk 2 — індекс

> Статус: **сервісний індекс (навігація)** · Оновлено: 2026-12-25 · Мова: uk (en — похідна, див. [docs/19 §6](19-core-docs-transformation.md#6-двомовність-uk--en))
> Джерело істини: `schemas/*.schema.json` > [`terminology/terms.yaml`](../terminology/terms.yaml) + [naming-rules](../terminology/naming-rules.md) > [docs/01](01-charter-and-scope.md) + [ADR-0001](adr/0001-architecture-and-owner-decisions.md).
> **Публікація:** архівні оцінки (`docs/15`, `docs/16`) та окремий пакет `local-inspector/` у публічному репозиторії **не публікуються** (див. `.gitignore`); решта документів, включно з `docs/adr/`, `AGENTS.md` та `.agents/skills/`, доступна публічно.
> Цей файл **не переозначує факти** — він лише показує, де вони живуть. Правило «один факт — один власник» — [docs/19 §4](19-core-docs-transformation.md#4-карта-власників-фактів-single-source-of-truth).

---

## 1. Як читати документацію

**Класи документів:**

| Клас | Що це | Правило зміни |
|---|---|---|
| **Нормативний** | межі, вимоги, ADR, схеми, реєстр термінів | лише через ADR / `contract-sync-checklist` |
| **Похідний** | контракти, термінологія, профіль | генерується або перевіряється зі схеми/реєстру/даних |
| **Операційний** | крони, тести, споживач, безпека | синхронізується з `.github/workflows` і CI |
| **Історичний** | архівні оцінки | змістовно не редагується; лише маркер `superseded` |
| **Робочий** | план, ревізії, цей індекс | оновлюється з датою й статусом |

**Пріоритет при розбіжностях:** схема → реєстр термінів → нормативний документ. Числа й факти не дублюються між документами: похідний документ посилається на власника.

**Мова:** українська — джерело істини; англійська — майбутній **похідний** переклад (`po4a`), не навпаки. Ідентифікатори (поля, `enum`-и, статуси, назви файлів, `term.id`) **не перекладаються**. План — [docs/19 §6](19-core-docs-transformation.md#6-двомовність-uk--en).

---

## 2. Основні документи `docs/00..22`

| № | Файл | Клас | Статус | Роль / джерело істини |
|---|---|---|---|---|
| 00 | [00-glossary-and-concepts.md](00-glossary-and-concepts.md) | нормативний | актуальний | Глосарій і базові поняття |
| 01 | [01-charter-and-scope.md](01-charter-and-scope.md) | нормативний | актуальний | Межі проєкту (IN/OUT); узгоджено з `ADR-009`, `ADR-010` |
| 02 | [02-source-analysis.md](02-source-analysis.md) | нормативний | актуальний | Дос'є `hoe.com.ua`; XLSX — окреме джерело `subqueues` |
| 03 | [03-community-profile.md](03-community-profile.md) | похідний | актуальний | Профіль громади (67 н.п.) |
| 04 | [04-address-editorial-rules.md](04-address-editorial-rules.md) | нормативний | актуальний | Адресні правила й виключення |
| 05 | [05-gpv-specification.md](05-gpv-specification.md) | нормативний | актуальний | Специфікація ГПВ (12 підчерг) |
| 06 | [06-outages-specification.md](06-outages-specification.md) | нормативний | актуальний | Специфікація аварійних і планових |
| 07 | [07-data-contracts.md](07-data-contracts.md) | похідний | актуальний | Контракти даних; джерело — `schemas/` |
| 08 | [08-scheduling-and-operations.md](08-scheduling-and-operations.md) | операційний | актуальний | Крони, concurrency, rollover, retention |
| 09 | [09-testing-and-quality.md](09-testing-and-quality.md) | операційний | актуальний | Тестування та DoD |
| 10 | [10-consumer-guide.md](10-consumer-guide.md) | операційний | актуальний | Посібник споживача; контракт пошуку — §9 |
| 11 | [11-security-licensing-ethics.md](11-security-licensing-ethics.md) | операційний | актуальний | Безпека, ліцензії, етика |
| 12 | [12-implementation-roadmap.md](12-implementation-roadmap.md) | нормативний | актуальний | Порядок робіт і структура коду |
| 13 | [13-technical-requirements.md](13-technical-requirements.md) | нормативний | актуальний | Вимоги й критерії приймання; FR-17…FR-19 |
| 14 | [14-terminology.md](14-terminology.md) | похідний | актуальний | Термінологія (генерується з `terms.yaml`) |
| 15 | `15-readiness-assessment.md` | історичний | локальний; `superseded by docs/17` | Оцінка готовності 2026-11-29 |
| 16 | `16-implementation-review.md` | історичний | локальний; `superseded by docs/17` | Ревізія реалізації 2026-11-30 |
| 17 | [17-modernization-plan.md](17-modernization-plan.md) | робочий | актуальний | Майстер-план `subqueues` + `stats`; **Етап 0.8** — перегляд основної документації |
| 18 | [18-subqueues-readiness-review.md](18-subqueues-readiness-review.md) | робочий | актуальний | Ревізія готовності: факти, блокери, рекомендації |
| 19 | [19-core-docs-transformation.md](19-core-docs-transformation.md) | робочий | актуальний | План трансформації документації (W0–W5), двомовність |
| 20 | [20-modernization-analysis-and-optimization.md](20-modernization-analysis-and-optimization.md) | робочий | актуальний (P0/P1 + Хвилі 1–3 виконано) | Аналіз модернізації (`subqueues` + `stats`), емпірика кронів, беклог оптимізації |
| 21 | [21-stats-specification.md](21-stats-specification.md) | нормативний | актуальний | Специфікація модуля аналітики (`stats`: `ST-1`..`ST-13`) |
| 22 | [22-subqueues-address-quality-and-street-verification.md](22-subqueues-address-quality-and-street-verification.md) | робочий | виконано (`AQ-1..7`, `street-verify`) | Якість адрес довідника підчерг (`AQ-1`..`AQ-7`) і механізм звірки вулиць громади |
| — | [`adr/0001-architecture-and-owner-decisions.md`](adr/0001-architecture-and-owner-decisions.md) | нормативний | актуальний | Консолідовані ADR-001…010 |
| — | [`en/README.md`](en/README.md) | похідний | B1-пілот | Англомовний інформативний шар (`docs/en/00`, `docs/en/01`); uk — джерело |

> **Перехідний статус** означає: документ чинний, але ще фіксує старий скоуп (без `subqueues`/`stats`) і буде узгоджений на **Етапі 0.8** ([docs/17](17-modernization-plan.md)) за планом [docs/19](19-core-docs-transformation.md). Станом на 2026-12-02 таких документів **немає**: W1 виконано.

---

## 3. Контракти, терміни, службові файли

| Файл | Роль |
|---|---|
| [`schemas/`](../schemas/) + [schemas/README.md](../schemas/README.md) | Нормативні JSON Schema (Draft 2020-12) |
| [`terminology/terms.yaml`](../terminology/terms.yaml) | Машинний реєстр термінів (uk/en) |
| [terminology/naming-rules.md](../terminology/naming-rules.md) | Правила найменування та ID |
| [docs/14](14-terminology.md) | Похідний довідник термінів (генерується) |
| [README.md](../README.md) | Публічний опис проєкту |
| [AGENTS.md](../AGENTS.md) | Інваріанти для агентів/розробників |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | Внесок, перевірки, контракти |
| [CHANGELOG.md](../CHANGELOG.md) | Історія змін (кожен контракт/контур) |
| [SOURCES.md](../SOURCES.md) | Джерела, хеші, атрибуція |
| [NOTICE](../NOTICE), [SECURITY.md](../SECURITY.md), [LICENSE](../LICENSE), [LICENSE-DATA](../LICENSE-DATA) | Ліцензії, безпека, повідомлення |
| [`config.yaml`](../config.yaml) | Конфігурація рантайму |
| [`.github/workflows/`](../.github/workflows/) | CI та бойові крони |
| `local-inspector/README.md` | Локальний інспектор даних (окремий локальний пакет) |

---

## 4. Де що шукати (факт → документ)

| Питання | Відповідь |
|---|---|
| Що входить / не входить у проєкт | [docs/01](01-charter-and-scope.md) + ADR |
| Як поводиться `hoe.com.ua`, які ендпоінти | [docs/02](02-source-analysis.md) |
| Які населені пункти й вулиці громади | [docs/03](03-community-profile.md) + `data/reference/community-profile.json` |
| Як чистяться адреси, що виключається | [docs/04](04-address-editorial-rules.md) + `data/reference/*.json` |
| Формат ГПВ (12 підчерг × 48 капсул) | [docs/05](05-gpv-specification.md) |
| Формат аварійних і планових | [docs/06](06-outages-specification.md) |
| Як обчислюється аналітика (`stats`, `combined`, `by_okruh`, `coverage`) | [docs/21](21-stats-specification.md) |
| Точні поля JSON і схеми | [docs/07](07-data-contracts.md) + `schemas/` |
| Крони, concurrency, retention, `exit`-коди | [docs/08](08-scheduling-and-operations.md) |
| Тести, DoD, CI | [docs/09](09-testing-and-quality.md) |
| Як споживати дані (SvitloSk) | [docs/10](10-consumer-guide.md) |
| Безпека, ліцензії, етика | [docs/11](11-security-licensing-ethics.md) |
| Порядок робіт і структура коду | [docs/12](12-implementation-roadmap.md) |
| Вимоги й критерії приймання | [docs/13](13-technical-requirements.md) |
| Терміни та `enum`-и | [`terms.yaml`](../terminology/terms.yaml) + [docs/14](14-terminology.md) |
| Що планується далі | [docs/17](17-modernization-plan.md) + [docs/18](18-subqueues-readiness-review.md) + [docs/19](19-core-docs-transformation.md) + [docs/20](20-modernization-analysis-and-optimization.md) |

---

## 5. Як оновити документ

1. Визначте власника факту за [картою](19-core-docs-transformation.md#4-карта-власників-фактів-single-source-of-truth); не дублюйте текст.
2. Дотримуйтесь шапки: `Статус · Клас · Оновлено · Джерело істини · Мова` ([docs/19 §3.2](19-core-docs-transformation.md#32-стандарт-шапки-документа-новий)).
3. Для схем/`enum`-ів/контурів — [contract-sync-checklist](../.agents/skills/contract-sync-checklist/SKILL.md).
4. Оновіть `CHANGELOG.md`; перевірте посилання й терміни.
5. Для перекладу — спочатку uk, потім en (похідна); ID не перекладаються ([docs/19 §6](19-core-docs-transformation.md#6-двомовність-uk--en)).

**Мінімальні перевірки перед PR:**

```powershell
.venv\Scripts\python.exe tools/check_links.py
.venv\Scripts\python.exe tools/term_lint.py
.venv\Scripts\python.exe tools/term_render.py --check
.venv\Scripts\python.exe tools/validate_schemas.py
```

---

## 6. Стан індексу

- Індекс охоплює `docs/00..20`, ADR, схеми, реєстр термінів і службові файли.
- Повнота перевіряється вручну; у W5 ([docs/19](19-core-docs-transformation.md#5-хвилі-трансформації)) планується `tools/docs_index_check.py`.
- Станом на 2026-12-05 **Етап 0.8** і **Етапи 0–5** плану [`docs/17`](17-modernization-plan.md) (`subqueues` + `stats`), а також пакети **P0/P1** з [`docs/20`](20-modernization-analysis-and-optimization.md) реалізовано; відкриті задачі точності `stats` і подальших оптимізацій відстежуються в [`docs/20`](20-modernization-analysis-and-optimization.md).
- Історія: створено 2026-12-02 як крок **W0** плану [docs/19](19-core-docs-transformation.md).
