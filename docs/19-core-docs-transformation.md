# 19. План трансформації основних документів проєкту

> Статус: **пропозиція / робочий план; не нормативний документ** · Дата: 2026-12-02 · База: коміт `4756b37` + [docs/17](17-modernization-plan.md), [docs/18](18-subqueues-readiness-review.md).
> Роль: деталізує **Етап 0.8** плану модернізації (`docs/17`) — «перегляд та внесення змін в основну документацію проєкту».
> Цей документ **не змінює** код, схеми, `config.yaml`, `terminology/` і чинні нормативні документи; він описує, як і в якому порядку їх змінювати.
> Термінологія: джерело істини — [`terminology/terms.yaml`](../terminology/terms.yaml) + [naming-rules](../terminology/naming-rules.md); цільова модель — **двомовна** (uk — джерело, en — похідний переклад, див. §6).
> Публікація: архівні оцінки (`docs/15`, `docs/16`) та AI-інструкції (`AGENTS.md`, `.agents/`) у публічному репозиторії не публікуються (див. `.gitignore`); решта документів, включно з `docs/adr/`, доступна публічно.

---

## 0. Резюме

**Мета:** привести основні документи проєкту в стан, коли (а) скоуп `subqueues`/`stats` узгоджений у всіх документах; (б) кожен факт має єдиного власника; (в) контракти (`schemas/`) і терміни (`terms.yaml`) синхронні з текстом; (г) структура готова до двомовності **без переписування** документів.

**Не входить:** реалізація `subqueues`/`stats`; написання нових схем; повний переклад англійською зараз (лише підготовка B0–B1, §6).

**Результат:** 6 хвиль (W0–W5), ~6–8 окремих PR, бінарний DoD (§11), оцінка **8–13 людино-днів** документаційної роботи. Код не блокується хвилями W4–W5.

**Ключове рішення:** українська — джерело істини; англійська — **похідний** переклад (`po4a`), ніколи не навпаки; термінологічний реєстр — єдине місце, де термін має uk/en одночасно.

---

## 1. Проблема і факти

Спирається на ревізію [docs/18](18-subqueues-readiness-review.md) (там — докази й номери рядків).

| Проблема | Факт | Наслідок |
|---|---|---|
| Скоуп | 5 чинних документів (плюс архівний `docs/15`) прямо забороняють «адреса → підчерга»/XLSX: [docs/01](01-charter-and-scope.md) §5.2, [docs/02](02-source-analysis.md) §3.4, [docs/10](10-consumer-guide.md) §8, [docs/13](13-technical-requirements.md) §10, [README.md](../README.md) | Будь-який код `subqueues` починається на суперечливій базі |
| Неповний перелік правок | `docs/17` §0.3 згадує ~11 документів; фактично потрібні 20+ (Додаток A) | Правки «забудуть» половину документів |
| Дрейф чисел | 8→16 схем; 5→7 контурів; 69/8 термінів; 889/918 вулиць; 4/7 workflows (факт — 9 файлів); `docs/15/16` без маркера `superseded` | Кожен новий PR змушує перевіряти все вручну |
| Джерело істини | `docs/12` оголошує себе джерелом структури коду; `docs/17` — «єдина точка істини» | Два конкуруючі джерела; ADR-009 немає місця (`0001` vs `0002`) |
| Терміни | `term.subqueue` уже зайнятий (підчерга ГПВ); `data_branch` відсутній; `terms.schema.json` — `additionalProperties: false`; `docs/04` типи без `алея` | Нові терміни неможливо додати без зміни схеми; колізія назв модуля й терміна |
| Двомовність | `terms.yaml` має uk/en, документи — лише uk; немає `po4a`-каркаса, глосарію перекладу, списку «не перекладати» | Пізніший переклад коштує дорого; ризик перекласти ID/статуси |
| Критерій якості | `docs/13` §9.1: «жодних суперечностей між документами» | Зараз не виконується; немає машино-перевірюваного способу це довести |

**Висновок:** це не «косметика документації», а борг, який блокує контракти й терміни. Тому трансформація — окремий керований етап (Етап 0.8), а не «попутні правки».

---

## 2. Принципи

| # | Принцип | Практичний наслідок |
|---|---|---|
| P1 | `schemas/` > `terms.yaml` > `docs/` | Проза не може суперечити схемі; терміни — з реєстру |
| P2 | **Один факт — один власник** | Документ-похідна посилається, а не переказує (таблиця §4) |
| P3 | uk — джерело, en — похідна | en не редагується окремо; розбіжність → спочатку uk |
| P4 | Контракти-first | Нові терміни/enum-и → спочатку `terms.yaml` + `schemas/`, потім текст |
| P5 | Мінімальні правки | Не переписувати документ, якщо достатньо нової секції |
| P6 | Історичні документи не редагуються | `docs/15/16` — лише банер `superseded` |
| P7 | Одна хвиля — один PR | Зелений CI, запис у `CHANGELOG.md`, відкат = revert PR |
| P8 | Жодних «голих» чисел | Кожне число в прозі або зі схеми, або відтворюване командою |
| P9 | Двомовність не блокує v1 | Але жодне рішення не має її ускладнювати |

---

## 3. Цільова структура документів

### 3.1. Класи документів

| Клас | Документи | Правило |
|---|---|---|
| **Нормативні** | `docs/01`, `docs/13`, `docs/adr/0001`, `schemas/*.json`, `terminology/terms.yaml` | Змінюються лише через ADR/contract-sync; найвищий пріоритет |
| **Похідні** | `docs/07`, `docs/14`, `docs/03` | Генеруються або перевіряються зі схем/термінів/даних |
| **Операційні** | `docs/08`, `docs/09`, `docs/10`, `docs/11` | Описують процеси; синхронні з `.github/workflows` і CI |
| **Історичні** | `docs/15`, `docs/16` | Незмінні; лише статус `superseded by docs/17` |
| **Робочі** | `docs/17` (план), `docs/18` (ревізія), `docs/19` (цей план) | Не нормативні; оновлюються вільно, але з датою й статусом |

### 3.2. Стандарт шапки документа (новий)

```markdown
> Статус: <нормативний | похідний | операційний | історичний | робочий> · Оновлено: YYYY-MM-DD
> Джерело істини: <документ/схема/реєстр> · Мова: uk (en — похідна, див. docs/19 §6)
```

### 3.3. Індекс документів

Створити `docs/README.md` — карту: номер, назва, клас, статус, джерело істини, мова, дата оновлення, залежності. Це єдина точка навігації; `README.md` проєкту посилається на неї. Майбутній `tools/docs_index_check.py` перевіряє повноту (опційно, W5).

### 3.4. Стабільні anchor-и для перекладу

Заголовки не перейменовувати без потреби; посилання — на файл + заголовок (не на номери рядків); у таблицях — короткі клітинки; без вбудованого HTML і скріншотів із текстом.

---

## 4. Карта власників фактів (single source of truth)

| Факт | Канонічне джерело | Похідні/посилання | Споживачі |
|---|---|---|---|
| Межі проєкту, IN/OUT | `docs/01` + `ADR-009` | `README`, `docs/10`, `docs/13` | власник, розробники |
| Поведінка джерела `hoe.com.ua` | `docs/02` | `docs/05`, `docs/06`, `docs/08` | парсери |
| Профіль громади (67 н.п.) | `data/reference/community-profile.json` + схема | `docs/03` | `community.py`, `subqueues` |
| Адресні правила/виключення | `docs/04` + `data/reference/address-rules.json` + `exclusions.json` | `docs/06`, `docs/10` | `normalize.py`, `houses.py` |
| ГПВ (12 підчерг) | `docs/05` | `docs/07`, `docs/09` | `gpv/*` |
| Адресні відключення | `docs/06` | `docs/07`, `docs/10` | `eventlist.py`, `identity.py` |
| Контракти JSON | `schemas/*.schema.json` | `docs/07` | споживачі |
| Операції/крони/retention | `docs/08` | `.github/workflows/*`, `docs/09` | CI, watchdog |
| Тести/DoD | `docs/09` | CI | розробники |
| Споживацький контракт | `docs/10` | — | SvitloSk |
| Безпека/ліцензії/етика | `docs/11` + `SOURCES`/`NOTICE`/`SECURITY` | `docs/02` | власник |
| Дорожня карта/структура коду | `docs/12` | `docs/16` (архів) | розробники |
| Вимоги/критерії приймання | `docs/13` | `docs/17` | усі |
| Терміни/enum-и | `terminology/terms.yaml` | `docs/14` (генерується) | усі |
| План модернізації | `docs/17` | `docs/18`, `docs/19` | власник |

**Правило:** якщо факт з'являється у другому документі — це або посилання, або похідна таблиця з джерелом; переказ «своїми словами» заборонений.

---

## 5. Хвилі трансформації

### W0. Інвентаризація і «заморожування» (0,5 дня)

- Створити `docs/README.md` (індекс), шапки за §3.2, матрицю §4.
- Зафіксувати перелік 16 прогалин `docs/17` §0.3 (Додаток A) як чекліст.
- **Нічого змістовно не редагувати**; лише структура.
- **DoD:** індекс повний; `check_links` зелений; жодних змін фактів.

### W1. Скоуп і ADR (1–2 дні)

- `ADR-009` у [docs/adr/0001](adr/0001-architecture-and-owner-decisions.md) (або `0002` — рішення власника D2, [docs/18](18-subqueues-readiness-review.md) §8.1).
- [docs/01](01-charter-and-scope.md): §3, §5.1, §5.2, §5.3 (нові IN/OUT: довідник `subqueues`, `stats`; заборона домислювання/PDF/UI v1).
- [docs/02](02-source-analysis.md) §3.3–3.4; [docs/10](10-consumer-guide.md) §8; [docs/13](13-technical-requirements.md) §2, §3, §6, §10; [docs/00](00-glossary-and-concepts.md) §1, §4; [docs/12](12-implementation-roadmap.md) (ADR, контури, changelog); `README.md`; [AGENTS.md](../AGENTS.md).
- **DoD:** `grep`-матриця «жодного OUT-твердження про `subqueues`/XLSX»; `check_links`/`term_lint` зелені.

### W2. Контракти й терміни (3–5 днів) — **виконано 2026-12-03**

- `terms.schema.json`: поле `data_branch`; дозвіл значень `enum.subqueue_id` (`"1.1"`…`"6.2"`).
- `terms.yaml`: `enum.subqueue_id`, `enum.street_match`, `enum.subqueue_change_type`, `enum.house_kind`, `enum.coverage`; поля `data_available`, `coverage`, `house_key`, `street_match`, `reference_version`, `source_sha256`, `age_days`; `term.address_subqueue_index`; набори `dataset.subqueues`, `dataset.stats`; процеси `process.subqueues_sync`, `process.stats` — усе `status: proposed`. `data_branch: true` для 17 термінів; виправлено мертвий `code_refs` `term.gpv`.
- `tools/term_lint.py`: +`code_refs`, +`data_paths` (окрім `data_branch`), +`SUBQUEUE_IDS == enum.subqueue_id`, +скан `status="..."` у `src/`.
- `tools/term_render.py --write` → [docs/14](14-terminology.md) (з маркером `proposed`); [docs/07](07-data-contracts.md) §13 «Заплановані контракти»; [schemas/README.md](../schemas/README.md); `CHANGELOG.md`.
- Приватність і ліцензія XLSX: [docs/11](11-security-licensing-ethics.md) §1.3, [`SOURCES.md`](../SOURCES.md), [`NOTICE`](../NOTICE).
- **Перенесено у W3:** правки [docs/04](04-address-editorial-rules.md) (типи `алея`, будинкові класи, `house_key`), [docs/05](05-gpv-specification.md), [docs/06](06-outages-specification.md), [docs/03](03-community-profile.md), `CONTRIBUTING.md`, `SECURITY.md` — бо залежать від рішень B7/B8 і Етапу 0.
- **DoD:** `term_lint` (86 термінів, `SUBQUEUE_IDS` synced), `validate_schemas`, `term_render --check`, `check_links` — зелені.

### W3. Операції та споживач (1–2 дні) — **виконано 2026-12-03**

- [docs/08](08-scheduling-and-operations.md): `subqueues-sync` (`05:48`/`14:48`), `stats` у складі rollover, **контракт `exit`-кодів** (`0/10/1/2` + коміт статусу), `--local-xlsx` fallback, `ETag`/`304`, `robots.txt 404`, `concurrency`, watchdog-вікна, retention, runbook.
- [docs/09](09-testing-and-quality.md): DoD/CI (`mypy --strict src tests`, `ruff`), **політика `local-inspector`** (поза CI/DoD), DST-тести `2026-03-29`/`2026-10-25`, синтетичний XLSX, XLSX/`stats`-фікстури, property-інваріанти.
- [docs/10](10-consumer-guide.md): приклади контракту пошуку (§9.1) із мультипідчергою, alias, селом-тезкою та `not_found`.
- [docs/13](13-technical-requirements.md): NFR-12 (XLSX-fetch: discovery/`ETag`/fallback), NFR-13 (OOXML без `openpyxl`).
- [docs/17](17-modernization-plan.md) V.2: DoD вирівняно з фактичним CI; `local-inspector` прибрано з DoD.
- `local-inspector/README.md`: 5 поточних + 2 заплановані контури; пакет поза CI/DoD.
- **PR-4:** виправлено `tests/unit/test_manifest.py:87` (`dict[str, Any]`) → `mypy --strict src tests` зелений; `pytest-of-*/` додано в `.gitignore`.
- **DoD:** `mypy --strict src tests`, `ruff check`/`format`, `pytest` (у CI), `validate_schemas`, `term_lint`, `term_render --check`, `check_links` — зелені.

### W4. Двомовність — підготовка (2–3 дні, §6) — **виконано 2026-12-03**

- `ADR-010 «Мовна політика»` у [docs/adr/0001](adr/0001-architecture-and-owner-decisions.md): uk — джерело, en — похідна; ID не перекладаються.
- `po4a.cfg`, [`po/README.md`](../po/README.md), [`terminology/glossary.uk-en.md`](../terminology/glossary.uk-en.md) (глосарій + список «не перекладати»).
- Пілот **B1**: [`docs/en/README.md`](en/README.md), [`docs/en/00`](en/00-glossary-and-concepts.md), [`docs/en/01`](en/01-charter-and-scope.md).
- `tools/check_i18n.py` (структурна перевірка без `po4a`) + soft-fail крок у `ci.yml`; `po4a` — dev-only.
- **DoD:** en-пілот збирається/наявний; 100 % термінів мають uk/en; CI не ламається.
- **B2–B3** (усі документи + публікація en) — окрема ініціатива після стабільного v1.

### W5. Прибирання і статуси (0,5–1 дня) — **виконано 2026-12-03**

- [docs/15](15-readiness-assessment.md)/[docs/16](16-implementation-review.md): банер `superseded by docs/17` (локальні, не публікуються).
- `docs/17` (Етап 0.8 → виконано), `docs/18` §11 (стан після Етапу 0.8), `docs/12` (changelog 1.5), `docs/README` (індекс і статуси) — актуалізовано.
- Фінальний аудит «жодних суперечностей» (`docs/13` §9.1) для `docs/00–14` + `README`; `check_links`, `term_lint`, `term_render --check`, `validate_schemas`, `check_i18n` — зелені.
- **DoD:** усі критерії §11 виконані → **Етап 0.8 завершено**.

**Залежності:** W1 → W2 → W3; W4 — після W1/W2 (паралельно з W3); W5 — остання. Код `subqueues` — лише після W1+W2 (Етапи 0 і 3–5 плану).

> **Стан на 2026-12-03:** **Етап 0.8 завершено.** W0 — індекс; W1 — `ADR-009` + скоуп; W2 — терміни/валідатор/`docs/07` §13/приватність; W3 — операції/DoD/приклади; W4 — `ADR-010`/`po4a`/глосарій/en-пілот; W5 — статуси, `superseded`, фінальний аудит. Далі — **Етап 0** плану [`docs/17`](17-modernization-plan.md).

---

## 6. Двомовність (uk → en)

### 6.1. Поточний стан

- `terms.yaml` уже має `uk`/`en` для кожного терміна — це **єдиний** двомовний шар сьогодні.
- `docs/00..14` — українською; рішення 14А (`docs/17` §0.1 п. 14): докстрінги в `src/` — англійською, документація — українською; повний двомовний контрактний шар (`summary_text: {uk, en}`, `docs/en` через `po4a`) — **окрема майбутня ініціатива**.
- Немає: глосарію перекладу, `po4a`-конфігу, правил «не перекладати», CI-перевірки.

### 6.2. Цільова модель

1. **uk — нормативне джерело.** Будь-яка змістова правка робиться українською; en оновлюється похідно.
2. **en — інформативний переклад**, версійно прив'язаний до uk-версії; у шапці en — «informative translation; uk prevails».
3. **Ідентифікатори не перекладаються:** `schema_version`, назви полів, enum-значення (`ok`, `waiting`, `blocked`…), `dataset`/`slice`, `file names`, `term.id`, `enum.id`, `contour`-назви.
4. **Терміни — лише через реєстр:** кожен термін/enum має uk + en; у тексті — uk-назва + ID у backticks; en-текст бере термін з реєстру, а не «на око».
5. **Перекладається лише проза** (заголовки, пояснення, приклади). Таблиці/схеми/код — ні.
6. **`docs/14` — похідний** від `terms.yaml`; для en — генерується `term_render.py` з `en`-полів (окремий режим у майбутньому), а не перекладається вручну.
7. **UI/панель** — окремо: `summary_text` у майбутньому `{uk, en}`; не входить у v1.

### 6.3. Правила, що роблять переклад дешевим (вносити вже зараз)

- Один термін = один registry-ID; без синонімів у прозі (синоніми — лише в `aliases_*`).
- Короткі речення; без ідіом, гри слів, складносурядних «нанизувань».
- Без вбудованого HTML, скріншотів із текстом, ASCII-арту зі словами.
- Стабільні заголовки; посилання на файл/заголовок, не на номер рядка.
- Дати — ISO `YYYY-MM-DD`; числа — з пробілами-розділювачами; одиниці — з реєстру.
- Не скорочувати без глосарію; уніфікувати звертання (без «ти/ви»-варіацій).
- Нові терміни — спочатку в `terms.yaml` (uk+en), потім у документі.

### 6.4. Технічний пайплайн (B0–B1)

```ini
# po4a.cfg (приклад; створюється на W4)
[po4a_langs] en
[po4a_paths] po/docs/$master.pot $lang:po/docs/$master.po
[type: markdown] docs/00-glossary-and-concepts.md $lang:docs/en/00-glossary-and-concepts.md
[type: markdown] docs/01-charter-and-scope.md $lang:docs/en/01-charter-and-scope.md
```

```powershell
# оновлення .po після змін uk-джерела
po4a-updatepo -f po4a.cfg
# збирання en-документів (перевірка свіжості)
po4a --no-translations po4a.cfg   # лише структура
po4a po4a.cfg                     # повна збірка
```

- `po4a` — **dev-only** інструмент (не рантайм-залежність, не в `pyproject` runtime).
- CI: перевірка, що `docs/en/*.md` відповідають поточним `.po` (спочатку `continue-on-error`, після стабілізації — обов'язково).
- Глосарій: `terminology/glossary.uk-en.md` або секція в `terms.yaml` (рішення W4).

### 6.5. Етапи двомовності

| Етап | Зміст | Критерій |
|---|---|---|
| **B0** | ADR-010, глосарій, список «не перекладати», `po4a.cfg`, шапки | 100 % термінів uk/en; правила зафіксовані |
| **B1** | Пілот: `docs/00`, `docs/01` → en; CI soft-check | en-пілот збирається; розбіжностей немає |
| **B2** | `docs/02..14` → en; `docs/14` генерується | Усі нормативні документи мають en |
| **B3** | Публікація en (README/Pages), мовний перемикач | en доступний; uk — за замовчуванням |

B0–B1 — частина Етапу 0.8; B2–B3 — окрема ініціатива **після** стабільного v1 (не блокують `subqueues`).

### 6.6. Ризики двомовності

| Ризик | Пом'якшення |
|---|---|
| Дрейф перекладу | CI-перевірка свіжості; en-шапка «informative» |
| Дорога підтримка | Перекладати лише нормативні + операційні; історичні — ні |
| Переклад ID/статусів | Список «не перекладати» + рев'ю |
| `po4a` і складні таблиці | Стандарт §6.3; вузькі таблиці; перевірка рендеру |
| Юридична плутанина | uk prevails; en — довідково |

---

## 7. Термінологічна політика

1. **Реєстр — джерело:** новий термін/enum → `terminology/terms.yaml` (`id`, `kind`, `uk`, `en`, `definition_uk/en`, `aliases_*`, `status`, `since`), потім `terms.schema.json` (якщо треба), потім `docs/14`, потім проза.
2. **ID — ASCII, незмінні:** `term.*`, `enum.*`, `field.*`, `dataset.*`, `process.*`; ніколи не перекладаються й не перейменовуються (лише `deprecated` + `replaced_by`).
3. **Колізії:** `term.subqueue` (підчерга ГПВ) ≠ новий модуль; для довідника — окремий ID (напр. `term.address_subqueue_index`), не перевикористовувати наявний.
4. **Розширення `term_lint`:** `code_refs` (файл існує), `data_paths` (існує або позначено `data_branch`), `SUBQUEUE_IDS == enum.subqueue_id`, скан статус-літералів у `src/` (allowlist).
5. **`naming-rules.md`:** §3.1 +`subqueues-sync`,`stats`; правило «ID англійською, відображення uk/en»; докстрінги — англійською.
6. **Депрекація:** спочатку `status: deprecated` + `replaced_by`, через реліз — видалення; `docs/14` регенерується; старі терміни заборонені `term_lint`.
7. **Двомовність термінів:** `en`-поле обов'язкове з дня додавання; переклад прози не змінює реєстр; нові терміни без `en` → `term_lint` помилка.

---

## 8. Управління змінами та якість

| Механізм | Правило |
|---|---|
| Шапка | Статус, клас, дата, джерело істини, мова (§3.2) |
| CHANGELOG | Кожна зміна контракту/схеми/контуру/терміна — запис (вже вимагає `contract-sync-checklist`) |
| ADR-тригери | Зміна скоупу, новий enum/контур, `data_branch`, мовна політика, 4-й тип даних |
| PR-чекліст | `contract-sync-checklist` + docs-чекліст (§11) + `check_links`/`term_lint`/`term_render`/`validate_schemas` |
| Рев'ю | Власник — скоуп/ADR; контракти — схеми-first; переклад — глосарій |
| Заборона «сирітських фактів» | Число/твердження без джерела → прибрати або додати джерело |
| Заморожування історичних | `docs/15/16` — лише банер; змістовні правки заборонені |

---

## 9. Матриця «документ → зміни → залежність → критерій»

| Документ | Клас | Що змінюємо | Залежить від | Критерій |
|---|---|---|---|---|
| [docs/00](00-glossary-and-concepts.md) | нормативний | §1 (`ГПВ без адрес` → уточнення), §4 (контури 5→7), нові терміни | W2 | 0 суперечностей; терміни в реєстрі |
| [docs/01](01-charter-and-scope.md) | нормативний | §3, §5.1, §5.2, §5.3 | ADR-009 | IN/OUT узгоджені; `grep` чистий |
| [docs/02](02-source-analysis.md) | нормативний | §3.3–3.4 (XLSX-джерело `subqueues`) | W1 | Немає «поза скоупом» для XLSX |
| [docs/03](03-community-profile.md) | похідний | §4/§6.4 (публікація нових вулиць vs 4 села) | W2 | Узгоджено з рішенням 4А |
| [docs/04](04-address-editorial-rules.md) | нормативний | §2.2 (`алея`), §2.3 (класи будинків), §3 (фікси), §5 | W2 | Тести `test_community`/`test_normalize` |
| [docs/05](05-gpv-specification.md) | нормативний | §3 п.4 (уточнення «лише ГПВ»), константи | W2 | Немає конфлікту з XLSX |
| [docs/06](06-outages-specification.md) | нормативний | `subqueues` не змінює `address_status`; `stats` read-only | W2 | Узгоджено з 01/04 |
| [docs/07](07-data-contracts.md) | похідний | +10 контрактів, каталог, `contour` 5→7 | W2 | `validate_schemas` зелений |
| [docs/08](08-scheduling-and-operations.md) | операційний | +`subqueues-sync`, `stats`, `exit 10/2`, fallback | W3 | Відповідає workflows |
| [docs/09](09-testing-and-quality.md) | операційний | DoD/CI, DST, XLSX-фікстури | W3 | `mypy src tests` зелений |
| [docs/10](10-consumer-guide.md) | операційний | §8 → контракт пошуку (9 правил) | W3 | Приклади + `not_found` |
| [docs/11](11-security-licensing-ethics.md) | операційний | §1.3 (ПІБ у `docProps`), XLSX-умови | W2 | Атрибуція в `SOURCES`/`NOTICE` |
| [docs/12](12-implementation-roadmap.md) | нормативний | ADR, контури, changelog, `docs/17` | W1 | Один ADR-реєстр |
| [docs/13](13-technical-requirements.md) | нормативний | §2, §3, §5, §6, §7, §9.1, §10 | W1–W3 | 9 критеріїв приймання |
| [docs/14](14-terminology.md) | похідний | регенерація; en-режим (B2) | W2 | `term_render --check` |
| [docs/15](15-readiness-assessment.md) | історичний | лише банер `superseded` | W5 | Незмінний зміст |
| [docs/16](16-implementation-review.md) | історичний | лише банер `superseded` | W5 | Незмінний зміст |
| [docs/17](17-modernization-plan.md) | робочий | Етап 0.8, посилання на `docs/19` | W0 | Узгоджений з цим планом |
| [docs/18](18-subqueues-readiness-review.md) | робочий | статус, посилання на `docs/19` | W0 | — |
| [docs/19](19-core-docs-transformation.md) | робочий | цей документ; статус | — | — |
| [README.md](../README.md) | сервісний | повна таблиця документів, 4 модулі | W1, W5 | 0 битих посилань |
| [schemas/README.md](../schemas/README.md) | похідний | 8→16; правила зміни | W2 | Синхронно з `schemas/` |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | сервісний | скоуп, перевірки, ADR | W2 | Відповідає CI |
| [CHANGELOG.md](../CHANGELOG.md) | сервісний | записи хвиль | усі | Кожен PR має запис |
| [AGENTS.md](../AGENTS.md) | сервісний | нормативні джерела, контури, гілки | W1 | Узгоджено з `docs/01` |
| [SOURCES.md](../SOURCES.md) | сервісний | XLSX-джерело, 889/918 | W2 | Атрибуція й хеші |
| [NOTICE](../NOTICE), [SECURITY.md](../SECURITY.md) | сервісний | XLSX, ПІБ, ліцензії | W2 | Юридично коректно |
| `local-inspector/README.md` | сервісний | 5→7 контурів | W3 | Відповідає `CONTOUR_KEYS` |
| `.agents/skills/*` (4) | сервісний | `алея`, XLSX, docs/19, етапи | W2 | Скіли не суперечать плану |

---

## 10. Оцінка, ризики, відкат

| Хвиля | Оцінка | Основні ризики | Пом'якшення |
|---|---|---|---|
| W0 | 0,5 дн | Розростання інвентаризації | Фіксований перелік (Додаток A) |
| W1 | 1–2 дн | Скоуп-рішення затягується | Рішення D1/D2 ([docs/18](18-subqueues-readiness-review.md) §8.1) |
| W2 | 3–5 дн | Контракти/терміни тягнуть код | Спочатку `terms`+`schemas`, потім проза |
| W3 | 1–2 дн | Документи розійдуться з CI | DoD = фактичні команди CI |
| W4 | 2–3 дн | Дорогий переклад | Лише B0–B1; B2–B3 — після v1 |
| W5 | 0,5–1 дн | Забуті документи | Матриця §9 + `check_links` |

**Відкат:** кожна хвиля — окремий PR; revert не зачіпає код і дані. Єдиний ризик відкату — розсинхрон `docs/14` з `terms.yaml` (лікується `term_render --write`).

---

## 11. Критерії завершення (DoD)

- [ ] `ADR-009` існує; `ADR-010` (мова) — щонайменше запропонований.
- [ ] `docs/01` §3/§5.1/§5.2/§5.3, `docs/02`, `docs/10`, `docs/13`, `docs/00`, `docs/12`, `README` — узгоджені; 0 заборон нового скоупу.
- [ ] `docs/07` описує 16 схем; `schemas/README` = 16; приклади валідні.
- [ ] `terms.yaml` + `terms.schema.json` + `docs/14` синхронні; `term_lint` розширений; колізія `term.subqueue` розв'язана.
- [ ] `docs/08`/`docs/09` відтворюють фактичні workflows і CI; `exit`-контракт описаний.
- [ ] `docs/10` має контракт пошуку (9 правил) з прикладами.
- [ ] `docs/15`/`docs/16` — `superseded`; `docs/17`/`docs/18`/`docs/19` — актуальні статуси.
- [ ] `docs/README.md` — повний індекс; `README` проєкту — повна таблиця.
- [ ] `docs/11`, `SOURCES`, `NOTICE`, `SECURITY`, `LICENSE-DATA` — XLSX-атрибуція/приватність.
- [ ] B0–B1: 100 % термінів uk/en; en-пілот `docs/00`/`docs/01` збирається; CI soft-check.
- [ ] `check_links`, `term_lint`, `term_render --check`, `validate_schemas` — зелені.
- [ ] Кожна хвиля має запис у `CHANGELOG.md`; `docs/13` §9.1 підтверджено повним прогоном.
- [ ] Підпис власника: скоуп і мовна політика затверджені.

---

## Додаток A. Перелік прогалин `docs/17` §0.3 (16 позицій)

`docs/00` (§1, §4); `docs/02` (§3.3, §3.4); `docs/03` (§4, §6.4); `docs/04` (§2.2, §2.3, §3, §5); `docs/06` (§1, §3); `docs/09` (§2, §3, §5, §6); `docs/12` (§1, §8, §11); `docs/13` (§2, §3, §5, §6, §7, §9.1, §10); `docs/01` (§3, §4); `docs/15`/`docs/16` (superseded); `README.md`; `schemas/README.md`; `CONTRIBUTING.md`; `CHANGELOG.md`; `AGENTS.md`; `.agents/skills/community-forge/SKILL.md`.

## Додаток B. Приклад двомовного терміна (майбутній формат)

```yaml
- id: term.address_subqueue_index
  kind: domain
  uk: довідник «адреса → підчерга»
  en: address-to-subqueue index
  definition_uk: Ізольований довідник відповідності житлових адрес підчергам ГПВ.
  definition_en: An isolated mapping of residential addresses to GPV subqueues.
  aliases_uk: [реєстр підчерг за адресою]
  aliases_en: [address queue registry]
  data_paths: [data/subqueues/tree.json, data/subqueues/registry.json]
  status: canonical
  since: "1.0"
```

## Додаток C. Чекліст PR для хвилі

1. Шапка документа оновлена (статус/дата/джерело/мова).
2. Факти — з джерела; числа відтворювані.
3. `check_links` / `term_lint` / `term_render --check` / `validate_schemas` — зелені.
4. `CHANGELOG.md` — запис; для схем/контурів — `contract-sync-checklist`.
5. Перехресні посилання (включно з `docs/18`/`docs/19`) не биті.
6. Немає нових синонімів поза реєстром; uk/en терміни — в реєстрі.
7. Історичні документи не редаговані змістовно.

## Додаток D. Посилання

- [docs/17](17-modernization-plan.md) — майстер-план (Етап 0.8)
- [docs/18](18-subqueues-readiness-review.md) — факти й блокери
- [docs/01](01-charter-and-scope.md), [docs/07](07-data-contracts.md), [docs/08](08-scheduling-and-operations.md), [docs/09](09-testing-and-quality.md), [docs/10](10-consumer-guide.md), [docs/13](13-technical-requirements.md)
- [docs/14](14-terminology.md), [`terminology/terms.yaml`](../terminology/terms.yaml), [naming-rules](../terminology/naming-rules.md)
- [ADR-0001](adr/0001-architecture-and-owner-decisions.md), [schemas/README.md](../schemas/README.md), [AGENTS.md](../AGENTS.md), [CONTRIBUTING.md](../CONTRIBUTING.md)
- Скіли: [contract-sync-checklist](../.agents/skills/contract-sync-checklist/SKILL.md), [community-forge](../.agents/skills/community-forge/SKILL.md)
