# 09. Тестування та контроль якості

> Актуально · Оновлено: 2026-12-07 · Джерело істини: цей документ для QA

---

## 1. Принципи

- **Фікстури — золота колекція:** реальні знімки першоджерела, заморожені як еталон.
- **Контракт понад усе:** кожен вихідний файл валідний за JSON Schema.
- **Детермінованість:** тести не залежать від мережі та часу (час інжектується).
- **Replay:** історію можна перерахувати з сирих ревізій.

---

## 2. Структура тестів

```text
tests/
  unit/           нормалізація, виключення, event identity, GPV-граматика, watchdog, панель, workflows
  integration/    повний прогін контурів на фікстурах і приймальний набір
  golden/         синтетичні бінарні фікстури (мінімальний .xlsx для `subqueues`)
  fixtures/
    gpv/          блоки ГПВ (база, дельта, оновлення, скасування, шум)
    raw/          сирі знімки (shutdown_page, eventlist, gpv_page, news_list, news_gpv_item) з meta.json
```

Метадані фікстури (`fixtures/<name>/meta.json`): `url`, `fetched_at`, `sha256`, `expected`.

**Синтетичний XLSX:** у git комітиться лише мінімальний `.xlsx`, згенерований тестовим хелпером на `zipfile + lxml` (не `openpyxl`); реальний файл — лише локально в `tmp/subqueues_audit/` (ігнорується) і ніколи не комітиться (`docProps` містить ПІБ).

---

## 3. Обов'язкові набори фікстур

**ГПВ:**
- крапка після підчерги `5.1.`;
- кінець доби `22:00-00:00`;
- блок «Додаткові години» (дельта);
- неповний перелік 8 із 12 підчерг;
- `без відключень` / `вимкнень немає`;
- денні зрізи `(оновлено з 15:00)` / `(з 20:00)`;
- дата без року `на 28 листопада`;
- en dash `–` і дефіс `-`;
- шумові блоки (PDF/XLS, дисклеймери).

**Відключення:**
- порожній стан `Відключень не знайдено`;
- стан «не вибрано РЕМ»;
- таблиця з сусідніми громадами;
- `Першотравневе` (alias);
- технічні записи `Автодорога`, `оп.4/2`, `КТП`;
- дробові номери й дефіси `12-а`, `1-8`;
- багатоденна подія;
- зсув часу завершення.

**Підчерги / XLSX (`subqueues`):**
- `sharedStrings`, `inlineStr`, числові клітинки без `<v>` (301 значення + 7 порожніх), sparse `r`;
- HTML-замість-XLSX, `.xls`/`.ods`, zip-bomb (> 8 МБ / > 40 МБ / > 500 записів), XXE;
- 67/67 н.п., 4 села-тезки (`Залісся`, `Писарівка`, `Решнівка`, `Дубина`);
- `бул.Острозького`, `вул. Красносільська`, `урочищеНовики`, `алея Хохтіф`;
- ідемпотентність (той самий XLSX → `exit 10`, `sha256` не змінюється), `miss_count` 2-прогінний, `changes.json` > 30 днів.

**`stats` ([docs/21](21-stats-specification.md)):**
- `ends_at: null`, `completed -> min(resolved_at, ends_at)` (`ST-1`), `canceled`, `waiting` ≠ `0`, `interval union`, `houses: []`, `coverage`/`data_available`;
- уніфікація ключів через `classify_house_token()` (`ST-4`), матчинг за аліасами вулиць та виключення `disposition == "excluded"`;
- DST-доби `2026-03-29` (23 год) і `2026-10-25` (25 год);
- інтеграція з історичним `archive/subqueues/<date>_<sha>.json.gz` (`ST-5`, `ST-12`), OR-сітка мультипідчерг, `combined` і `by_okruh` (`ST-6`, `ST-7`, `ST-8`);
- зниження `coverage` при збоях телеметрії (`ST-3`), без хибних спрацювань на `source_state: "empty"`;
- тижнева агрегація `Пн–Нд`, `unique_houses_week` як set union, `recompute_frozen`.

---

## 4. Рівні тестування

| Рівень | Що перевіряє |
|---|---|
| Unit | нормалізація рядків/будинків, regex-патерни, `bind_date`, event identity |
| Golden | фікстура → очікуваний JSON (побайтово/семантично) |
| Integration | повний контур на фікстурах, атомарність запису |
| Contract | валідація вихідних файлів за `schemas/` |
| Property | інваріанти (див. §5) |
| Replay | перерахунок доби з `operational/raw` |
| Regression | повний набір перед релізом |

---

## 5. Property-тести (інваріанти)

1. `len(grid_48) == 48` і лише `[01]`.
2. `intervals` ↔ `grid_48` взаємно узгоджені.
3. `base + delta` = очікувана композиція (ідемпотентність порядку).
4. `intraday_override` не змінює капсули `< T_eff`.
5. Rollover ідемпотентний (`run; run` = `run`).
6. Event identity: повторний прогін не створює дублів.
7. Відсікання чужих громад — 100% на фікстурах.
8. `subqueues`: `SUBQUEUE_IDS == enum.subqueue_id`; повторний XLSX → `exit 10`, 0 змін вітрин.
9. `changes.json`: зникнення 1 прогін → запис живий (`miss_count=1`); 2 прогони → `removed`.
10. `stats`: `grid_48`-капсули ↔ години; `completed` обмежено `min(resolved_at, ends_at)` (`ST-1`); `ends_at: null` не завищує точні години; `combined.total_house_hours <= Σ(gpv + emergency + planned)`; `affected_addresses_pct` у `[0, 100]`; DST 23/25 год.
11. `workflows`: усі опитувальні workflow і `daily-rollover.yml` мають `id: dedup` для `schedule`.

---

## 6. CI-гейти

- `ruff check src tests tools`, `ruff format --check src tests tools`, `mypy --strict src tests`, `pytest`.
- Валідація всіх схем, прикладів, конфігу і довідників (`tools/validate_schemas.py`).
- `tools/term_lint.py` та `tools/term_render.py --check`: терміни в `docs/` і enum-и в `schemas/` відповідають `terminology/terms.yaml`; окремо перевіряються `SUBQUEUE_IDS == enum.subqueue_id`, `code_refs`, `data_paths` і статус-літерали в `src/`.
- `tools/check_links.py`: перевірка всіх відносних Markdown-посилань у репозиторії.
- `tools/check_i18n.py`: наявність/шапки/пари `docs/en/*` за `po4a.cfg` (до етапу B2 — **soft-fail**).
- Покриття ключових модулів (нормалізатор, GPV-двигун, identity) — ціль ≥ 85%.
- CI запускається на PR і на push у `main` (workflow `ci.yml`).
- **`local-inspector` — поза CI та DoD:** окремий пакет із власним `.venv`/git-репозиторієм (див. §8).

---

## 7. Definition of Done для змін коду

1. Нові/змінені патерни мають фікстуру.
2. Усі тести зелені; валідація схем проходить.
3. Оновлено відповідний документ `docs/`, якщо змінено поведінку/контракт.
4. Replay демонструє відтворюваність.

---

## 8. Окремий пакет `local-inspector`

- Не входить до `src/`, `tests/` і CI (окремий `.venv`, окремий git-репозиторій, прихований через `.git/info/exclude`).
- Його `ruff`/`mypy`/`pytest` не блокують DoD `docs/17`; за потреби — окремий workflow.
- Після Етапів 1–5 він читає нові контури (`subqueues-sync`, `stats`) і 4-сегментні архіви (`archive/stats/weekly/YYYY-Www.json`).
