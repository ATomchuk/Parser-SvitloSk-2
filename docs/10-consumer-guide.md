# 10. Посібник споживача даних

> Актуально · Оновлено: 2026-11-30 · Джерело істини: цей документ для інтеграції (SvitloSk)

Цей документ — для розробників застосунку SvitloSk та інших сервісів, що читають дані проєкту.

---

## 1. Що доступно

Живі JSON-файли публікуються в гілці **`data`** і на **GitHub Pages**:
- **GitHub Pages (рекомендовано):** `https://atomchuk.github.io/Parser-SvitloSk-2/data/` (напр. `https://atomchuk.github.io/Parser-SvitloSk-2/data/manifest.json`)
- **GitHub Raw (гілка `data`):** `https://raw.githubusercontent.com/ATomchuk/Parser-SvitloSk-2/data/data/`

| Набір | Файли | Призначення |
|---|---|---|
| Аварійні | `data/emergency/today.json`, `tomorrow.json` | Адреси аварій громади |
| Планові | `data/planned/today.json`, `tomorrow.json`, `upcoming.json` | Адреси планових робіт |
| ГПВ | `data/gpv/today.json`, `tomorrow.json` | 12 підчерг × 48 капсул |
| Маніфест | `data/manifest.json` | Хеші, `generated_at`, версії |
| Статуси | `data/status/*.json` | Свіжість і стан контурів |

---

## 2. Як виявляти зміни

1. Читати `data/manifest.json` (легкий).
2. Порівнювати `datasets.<name>.sha256` / `generated_at`.
3. Завантажувати лише ті файли, чий хеш змінився.

> Не покладайтеся на `Last-Modified`/CDN-кеш як на єдине джерело істини.

---

## 3. Кешування та поллінг

- GitHub Raw/CDN може кешувати відповіді (до кількох хвилин).
- Рекомендовано: поллінг `manifest.json` кожні 5–15 хв + cache-busting (`?v=<sha256>`).
- Для «свіжості» орієнтуйтеся на `status/*.json` (`last_success_at`).

---

## 4. Читання адресних даних

- Поділ: `dataset` (`emergency`/`planned`) + `slice` (`today`/`tomorrow`/`upcoming`).
- `event.state`: `upcoming/active/completed/restored/canceled`.
- `is_overdue` (лише `active`) — «триває понад прогноз, але ще на табло».
- `date` — доба; для `upcoming` — `null` і `horizon`.
- Адреси: `addresses[].street`, `houses[]`, `address_status`.
  `unverified_street` показуйте з обережністю (це може бути нова вулиця).

Рекомендоване відображення:
1. «Зараз» — `state=active`.
2. «Далі сьогодні» — `state=upcoming`.
3. «Завершені сьогодні» — `completed/restored/canceled`.
4. «Завтра» — `tomorrow`.
5. «Далі» — `upcoming`.

---

## 5. Читання ГПВ

- `subqueues["1.1"].grid_48` — 48 символів: `1` світло, `0` відключення.
- Для UI: індекс `k` відповідає інтервалу `[k*30хв, (k+1)*30хв)`.
- `intervals` — зручно для текстового подання.
- `status`: `waiting` — графік ще не опубліковано; `expired` — прострочений.
- `revisions_summary` — історія редакцій; `changed_subqueues` — що змінилося останнім.

---

## 6. Сумісність формату даних

- `schema_version` у кожному файлі — технічна позначка структури JSON (не версія самого парсера).
- Несумісна зміна схеми (`MAJOR`) потребує адаптації споживача.
- Сумісне доповнення (`MINOR`) дозволяє споживачу просто ігнорувати нові незнайомі поля.
- Маніфест містить актуальний `schema_version` для кожного набору.

---

## 7. Обробка помилок і порожніх станів

- `status=error/stale` → показуйте останні валідні дані + позначку «дані можуть бути застарілі».
- Порожній `events: []` при `status=ok` → відключень немає.
- `gpv.status=waiting` → «графік на завтра ще не опубліковано».

---

## 8. Обмеження

- Проєкт **не** надає мапінг «адреса → підчерга».
- Дані надаються «як є», без гарантій; першоджерело — обленерго.
- Будь ласка, поважайте ліміти: не робіть агресивний поллінг.
