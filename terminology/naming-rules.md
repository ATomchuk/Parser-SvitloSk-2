# Правила найменування та керування термінологією

> Актуально · Оновлено: 2026-12-03 · Джерело істини: `terminology/terms.yaml`

Цей документ фіксує **єдині правила імен** для документації, даних, коду й процесів.
Мета — щоб двомовна специфікація в майбутньому будувалася на стабільних ідентифікаторах,
а не на перекладених назвах. Сам реєстр валідується за `terminology/terms.schema.json`.

---

## 1. Три шари термінології

| Шар | Що містить | Де живе | Хто змінює |
|---|---|---|---|
| **Реєстр** | Канонічні ID, uk/en, визначення, аліаси | `terminology/terms.yaml` | Власник проєкту (PR) |
| **Документація** | Людський довідник | `docs/14-terminology.md` (генерується) | Генератор |
| **Код і дані** | Константи, enum-и, шляхи, назви процесів | `src/`, `schemas/`, `data/` | Розробник (за реєстром) |

**Правило:** реєстр — джерело істини. Якщо код і реєстр розійшлися — правий реєстр,
а розбіжність є дефектом, який ловить `tools/term_lint.py`.

---

## 2. Простори імен

| Простір | Префікс ID | Приклад | Формат |
|---|---|---|---|
| Доменний термін | `term.` | `term.gpv` | ASCII `lower_snake_case` |
| Поле даних | `field.` | `field.event_uid` | ASCII `lower_snake_case` |
| Enum-набір | `enum.` | `enum.event.state` | ASCII `lower_snake_case` |
| Набір даних | `dataset.` | `dataset.planned` | ASCII `lower_snake_case` |
| Процес | `process.` | `process.gpv_today` | ASCII `lower_snake_case` |
| Код | `code.` | `code.storage` | ASCII `lower_snake_case` |

ID **ніколи не перекладається** і не змінюється після статусу `canonical`.
Саме ID буде ключем для майбутніх перекладів і перехресних посилань.

---

## 3. Формати в різних шарах

Одне поняття може мати різне написання в різних шарах — але це має бути **зафіксоване**
в реєстрі, а не вигадане на місці.

| Шар | Формат | Приклад |
|---|---|---|
| Зовнішній ID контуру / статусу | `kebab-case` | `gpv-today`, `gpv-tomorrow` |
| Файл статусу | `<contour>.json` | `data/status/gpv-today.json` |
| Python-модуль / функція | `snake_case` | `run_gpv_today`, `gpv_engine` |
| Ключ JSON | `snake_case` | `event_uid`, `changed_subqueues` |
| Значення enum | `snake_case`, англійською | `unverified_street`, `layout_changed` |
| Шлях набору | `kebab-case` для контурів, `snake_case` для файлів | `data/gpv/today.json` |
| Файл документації | `NN-kebab-case.md` | `14-terminology.md` |
| Анкор заголовка | `kebab-case` | `#data-contracts` |

### 3.1. Обов'язкове зіставлення процесів

| Процес (ID) | Статус | Код | Дані |
|---|---|---|---|
| `emergency` | `data/status/emergency.json` | `run_emergency` | `data/emergency/` |
| `planned` | `data/status/planned.json` | `run_planned` | `data/planned/` |
| `gpv-today` | `data/status/gpv-today.json` | `run_gpv_today` | `data/gpv/today.json` |
| `gpv-tomorrow` | `data/status/gpv-tomorrow.json` | `run_gpv_tomorrow` | `data/gpv/tomorrow.json` |
| `rollover` | `data/status/rollover.json` | `run_daily_rollover` | `data/archive/` |
| `stats` | `data/status/stats.json` | `run_daily_rollover` / `analytics` | `data/stats/` |
| `subqueues-sync` | `data/status/subqueues-sync.json` | `run_subqueues_sync` | `data/subqueues/` |
| `watchdog` | — (Issue) | `run_watchdog` | — |

> `gpv_today` (підкреслення) — **лише** частина Python-імені. Зовнішній ID — `gpv-today`.

---

## 4. Правила

1. **ASCII в ідентифікаторах і шляхах.** Кирилиця — лише в людських назвах і визначеннях.
2. **Один концепт — один ID.** Синоніми зберігаються в `aliases_uk` / `aliases_en`, а не як нові терміни.
3. **Enum-значення не перекладаються** в даних. Українська назва — лише для відображення.
4. **Спочатку реєстр, потім код.** Новий термін спершу додається в `terms.yaml`, потім використовується.
5. **Не перейменовувати `canonical` без міграції.** Зміна ID — це `deprecated` + `replaced_by`.
6. **Однаковість у документах.** У тексті вживається канонічна українська назва; англійська — в дужках при першій згадці за потреби.
7. **Шляхи даних не містять українських слів.**
8. **Версія реєстру** збігається з `schema_version` контрактів (`1.0`), доки не змінено контракт.
9. **Мова коду та документації (ADR-010):** Python-докстрінги модулів, класів і функцій у `src/` пишуться англійською; документація (`docs/`), людські назви та визначення в `terms.yaml`, а також тексти панелі моніторингу й підсумків — українською.

---

## 5. Життєвий цикл терміна

```text
proposed → canonical → deprecated → removed
```

| Статус | Значення | Дія |
|---|---|---|
| `proposed` | Запропоновано, ще не нормативне | Можна вживати в обговоренні, не в контрактах |
| `canonical` | Нормативне | Використовується всюди |
| `deprecated` | Застаріле | Має `replaced_by`; лінтер попереджає |
| `removed` | Вилучене | Запис видаляється з реєстру після міграції |

Приклад заміни:

```yaml
- id: field.source_checked_at
  status: deprecated
  replaced_by: field.last_checked_at
```

---

## 6. Як додати або змінити термін

1. Відкрити PR із зміною `terminology/terms.yaml`.
2. Заповнити `id`, `kind`, `uk`, `en`, `definition_uk`, `definition_en`, `status`, `since`.
3. Якщо це enum — додати `values` з `value`, `uk`, `en`.
4. Оновити `docs/14-terminology.md` генератором (`python tools/term_render.py --write`).
5. Оновити документи/схеми/код, які використовують термін.
6. Прогнати лінтер: `python tools/term_lint.py`.

---

## 7. Автоматизована перевірка (`tools/`)

- `tools/term_lint.py`:
  - унікальність `id`;
  - відсутність `deprecated`-термінів у `docs/` (крім реєстру);
  - відповідність enum-значень у `schemas/*.schema.json` реєстру;
  - відповідність назв статус-файлів і процесів;
  - наявність `replaced_by` для `deprecated`.
- `tools/term_render.py`:
  - генерація та перевірка актуальності `docs/14-terminology.md` (`--write` / `--check`).

---

## 8. Підготовка до двомовності (без перекладу зараз)

- Усі заголовки документів отримують стабільні анкори (`{#section-id}`) — поетапно.
- Терміни в тексті вживаються за реєстром; переклад — окремий шар.
- Для майбутнього перекладу використовується `po4a`: джерело → `.pot` → `uk.po`/`en.po` → генеровані Markdown.
- Реєстр експортується як глосарій для перекладача.
- **Не** перекладаються: ID, enum-значення, ключі JSON, шляхи, назви процесів.
