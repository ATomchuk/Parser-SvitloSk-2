# 07. Контракти даних

> Актуально · Оновлено: 2027-01-01 · Джерело істини: цей документ + `schemas/*.schema.json`

Власний формат даних `schema_version: "1.0"`. Без зворотної сумісності зі старим SvitloSk.

---

## 1. Каталог файлів

```text
data/
  manifest.json
  reference/
    community-profile.json
    address-rules.json
    exclusions.json
  emergency/
    today.json
    tomorrow.json
  planned/
    today.json
    tomorrow.json
    upcoming.json
  gpv/
    today.json
    tomorrow.json
  display/
    today.json
    tomorrow.json
    summary.json
  stats/
    daily.json
    weekly.json
    monthly.json
    ops-weekly.json
  subqueues/
    tree.json
    registry.json
    changes.json
    state.json
  status/
    emergency.json
    planned.json
    gpv-today.json
    gpv-tomorrow.json
    rollover.json
    stats.json
    subqueues-sync.json
    subqueues-review.json
    subqueues-excluded.json
    unrecognized-addresses.json
  operational/
    revisions/YYYY-MM-DD/*.jsonl.gz
    raw/YYYY-MM-DD/*.html.gz
    telemetry/YYYY-MM-DD.jsonl
  archive/
    emergency/YYYY-MM-DD.json
    planned/YYYY-MM-DD.json
    gpv/YYYY-MM-DD.json
    stats/YYYY-MM-DD.json
    stats/weekly/YYYY-Www.json
    stats/monthly/YYYY-MM.json
    stats/ops/YYYY-Www.json
    subqueues/*.json.gz
```

> Примітка: файл вітрини `status/index.html` формується як build-артефакт для GitHub Pages і не комітиться у гілку даних; оперативні логи `operational/runs/YYYY-MM-DD.jsonl` зберігаються як артефакти GitHub Actions (10 днів).

---

## 2. Загальні правила

- UTF-8 без екранування кирилиці, відступ 2 пробіли.
- Час — `Europe/Kyiv`, ISO 8601 зі зміщенням: `2026-11-28T21:15:00+02:00`.
- Дата — `YYYY-MM-DD`.
- Поле часу за класом файлу:

| Клас файлу | Поле часу | Призначення |
|---|---|---|
| Файли даних (`emergency/*`, `planned/*`, `gpv/*`) | `generated_at` | Час останньої **реальної** зміни змісту |
| Маніфест (`manifest.json`) | `generated_at` | Час складання маніфесту та кожного набору |
| Довідники та сигнальний файл (`reference/*`, `unrecognized-addresses.json`) | `updated_at` | Час останнього оновлення довідника/сигналу |
| Статуси контурів (`status/*.json`) | `last_checked_at` | Час останньої перевірки джерела |
- Перезапис лише за реальної зміни змісту.
- **Канонічний JSON** (для хешу): UTF-8, `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, без завершального переводу рядка.
  `sha256` у `manifest.json` обчислюється від канонічного подання, а не від файлу з відступами.
- Формат файлів на диску — з відступами 2 пробіли; хеш від цього не залежить.

---

## 3. Єдині enum-и

| Поле | Значення |
|---|---|
| `contour.status` | `ok · degraded · attention · error` |
| `slice.status` | `ok · waiting · stale · canceled · error` |
| `event.state` | `upcoming · active · completed · restored · canceled` |
| `address_status` | `verified · unverified_street · ambiguous_range · moved` |
| `gpv.status` | `waiting · initial · updated · canceled · expired` |
| `gpv.mode` | `base_schedule · delta_addition · intraday_override · text_command` |
| `changes[].type` | `added · time_changed · addresses_changed · state_changed · restored · canceled · rescheduled` |
| `source_state` | `ok · empty · blocked · layout_changed · http_error · maintenance` |

---

## 4. Матриця полів

| Поле | emergency | planned | gpv |
|---|---|---|---|
| `date` | так | так | так |
| `slice` | today/tomorrow | today/tomorrow/upcoming | today/tomorrow |
| `events[]` | так | так | — |
| `subqueues` | — | — | так |
| `is_overdue` | так (`true` лише для `active`, інакше `false`) | так (`true` лише для `active`, інакше `false`) | — |
| `resolved_at` | `completed/restored/canceled` | `completed/restored/canceled` | — |
| `revisions_summary` | — | — | так |
| `group_id` | за потреби | за потреби | — |

---

## 5. Адресний зріз (`emergency/*`, `planned/*`)

Поля події: `event_id`, `event_uid`, `previous_ids[]`, `kind`, `state`, `is_overdue`,
`created_at_source`, `starts_at`, `ends_at` (nullable), `resolved_at`, `first_seen_at`,
`last_seen_at`, `territory`, `addresses[]`, `changes[]`, `group_id` (optional).

```json
{
  "schema_version": "1.0",
  "dataset": "planned",
  "slice": "tomorrow",
  "date": "2026-11-28",
  "generated_at": "2026-11-27T17:10:05+02:00",
  "source_url": "https://hoe.com.ua/shutdown/all",
  "status": "ok",
  "events": [
    {
      "event_id": "pl-UA68040390130030445-20261128T0900-1a2b3c",
      "event_uid": "pl-UA68040390130030445-20261128T0900-1a2b3c",
      "previous_ids": [],
      "kind": "planned",
      "state": "upcoming",
      "is_overdue": false,
      "created_at_source": "20.11.2026",
      "starts_at": "2026-11-28T09:00:00+02:00",
      "ends_at": "2026-11-28T17:00:00+02:00",
      "resolved_at": null,
      "first_seen_at": "2026-11-27T17:10:05+02:00",
      "last_seen_at": "2026-11-27T17:10:05+02:00",
      "territory": {
        "community_id": "UA68040390000011141",
        "unit_type": "starostynskyi_okrug",
        "okrug_id": "voronkovetskyi",
        "okrug_name": "Воронковецький старостинський округ",
        "settlement_id": "UA68040390130030445",
        "settlement": "с. Воронківці"
      },
      "addresses": [
        {
          "street": "вул. Незалежності",
          "houses": ["61"],
          "houses_display": "61",
          "address_status": "verified",
          "raw_street": "Незалежності",
          "transformations": []
        }
      ],
      "changes": [
        {"at": "2026-11-27T17:10:05+02:00", "type": "added"}
      ]
    }
  ],
  "summary": {
    "total_events": 1,
    "active_or_upcoming": 1,
    "affected_settlements": 1
  }
}
```

Для `upcoming` поле `date` = `null`, а `horizon` = `{"from":"…","to":"…"}`.

Уточнення полів:
- `event_uid` — незмінний первинний ID; `event_id` — поточний канонічний (у нормі дорівнює `event_uid`; змінюється лише при merge/split, старі значення — в `previous_ids`).
- `street` — повна назва з типом (`вул. Острозького`); дорівнює `full_name` профілю громади.

---

## 6. ГПВ-зріз (`gpv/*`)

```json
{
  "schema_version": "1.0",
  "dataset": "gpv",
  "slice": "today",
  "date": "2026-11-28",
  "status": "updated",
  "revision": 2,
  "generated_at": "2026-11-28T00:03:10+02:00",
  "source_url": "https://hoe.com.ua/page/pogodinni-vidkljuchennja",
  "changed_subqueues": ["1.1", "5.1"],
  "unparsed_notice": null,
  "revisions_summary": [
    {
      "revision": 1,
      "at": "2026-11-27T19:45:00+02:00",
      "mode": "base_schedule",
      "changed_subqueues": ["1.1", "1.2", "2.1", "2.2", "3.1", "3.2", "4.1", "4.2", "5.1", "5.2", "6.1", "6.2"],
      "evidence_text": "Години відсутності електроенергії на 28 листопада",
      "block_hash": "9f2c41"
    },
    {
      "revision": 2,
      "at": "2026-11-27T23:50:00+02:00",
      "mode": "delta_addition",
      "changed_subqueues": ["1.1", "5.1"],
      "evidence_text": "Додаткові години відсутності: 1.1, 5.1 — 00:00–01:00",
      "block_hash": "c7ab08"
    }
  ],
  "subqueues": {
    "1.1": {
      "intervals": [{"from": "00:00", "to": "01:00"}, {"from": "12:00", "to": "16:00"}],
      "grid_48": "001111111111111111111111000000001111111111111111"
    },
    "1.2": {
      "intervals": [{"from": "08:00", "to": "12:00"}, {"from": "15:00", "to": "18:00"}],
      "grid_48": "111111111111111100000000111111000000111111111111"
    },
    "2.1": {
      "intervals": [{"from": "06:00", "to": "08:00"}, {"from": "12:00", "to": "15:00"}, {"from": "18:00", "to": "20:00"}],
      "grid_48": "111111111111000011111111000000111111000011111111"
    },
    "2.2": {
      "intervals": [{"from": "08:00", "to": "12:00"}, {"from": "16:00", "to": "19:00"}],
      "grid_48": "111111111111111100000000111111110000001111111111"
    },
    "3.1": {
      "intervals": [{"from": "12:00", "to": "16:00"}, {"from": "19:00", "to": "21:00"}],
      "grid_48": "111111111111111111111111000000001111110000111111"
    },
    "3.2": {
      "intervals": [{"from": "06:00", "to": "08:00"}, {"from": "16:00", "to": "18:00"}, {"from": "22:00", "to": "24:00"}],
      "grid_48": "111111111111000011111111111111110000111111110000"
    },
    "4.1": {
      "intervals": [{"from": "09:00", "to": "12:00"}, {"from": "16:00", "to": "19:00"}],
      "grid_48": "111111111111111111000000111111110000001111111111"
    },
    "4.2": {
      "intervals": [{"from": "16:00", "to": "19:00"}, {"from": "22:00", "to": "24:00"}],
      "grid_48": "111111111111111111111111111111110000001111110000"
    },
    "5.1": {
      "intervals": [{"from": "00:00", "to": "01:00"}],
      "grid_48": "001111111111111111111111111111111111111111111111"
    },
    "5.2": {
      "intervals": [{"from": "08:00", "to": "12:00"}, {"from": "18:00", "to": "22:00"}],
      "grid_48": "111111111111111100000000111111111111000000001111"
    },
    "6.1": {
      "intervals": [{"from": "08:00", "to": "12:00"}, {"from": "16:00", "to": "19:00"}],
      "grid_48": "111111111111111100000000111111110000001111111111"
    },
    "6.2": {
      "intervals": [{"from": "12:00", "to": "16:00"}, {"from": "19:00", "to": "22:00"}],
      "grid_48": "111111111111111111111111000000001111110000001111"
    }
  }
}
```

- `grid_48` — рівно 48 символів `[01]`.
- Відсутні підчерги все одно присутні з `intervals: []` і `grid_48` з 48 одиниць.

---

## 7. Статус контуру (`status/*.json`)

```json
{
  "schema_version": "1.0",
  "contour": "gpv-today",
  "status": "ok",
  "last_checked_at": "2026-11-28T06:35:12+02:00",
  "last_success_at": "2026-11-28T06:35:12+02:00",
  "last_data_change_at": "2026-11-28T00:03:10+02:00",
  "source_state": "ok",
  "consecutive_failures": 0,
  "last_error": null,
  "details": {}
}
```

`rollover.json` додатково містить `last_rollover_date`, `archived[]`, `advanced[]`.

Для контуру `stats` у `details` присутні два об'єкти готовності дайджестів із точними ключами `weekly_digest` і `monthly_digest`:

```text
{
  "details": {
    "weekly_digest": {
      "period": "2026-W52",
      "covered_days": 7,
      "expected_days": 7,
      "ready": true,
      "frozen": false,
      "revision": 1
    },
    "monthly_digest": {
      "period": "2026-12",
      "covered_days": 31,
      "expected_days": 31,
      "ready": true,
      "frozen": true,
      "revision": 1
    }
  }
}
```

`period` — очікуваний останній завершений ISO-тиждень / календарний місяць. `ready = period_ready(payload)`: `true` лише коли `status: "ok"`, `period.covered_days == period.expected_days` (календарна довжина), `missing_days == []` і `combined.data_available: true` (контракт `src/core/stats_readiness.py`, реекспортований зі `stats_guard.py`). `frozen = period.recompute_frozen is True`. Якщо архів відсутній або пошкоджений, об'єкт усе одно присутній: `period` = очікуваний id, `covered_days`/`expected_days`/`frozen`/`revision` = `null`, `ready: false`. Вкладеного ключа `digest_readiness` немає.

---

## 8. Маніфест (`manifest.json`)

```json
{
  "schema_version": "1.0",
  "data_contract": {
    "major": 1,
    "minor": 5
  },
  "generated_at": "2026-11-28T06:35:15+02:00",
  "datasets": {
    "emergency/today": {
      "path": "data/emergency/today.json",
      "schema_version": "1.0",
      "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "generated_at": "2026-11-28T06:30:00+02:00",
      "date": "2026-11-28",
      "status": "ok"
    }
  }
}
```

> **Версіонування контракту:** `src/core/manifest.py` емітує `"data_contract": {"major": 1, "minor": 5}` (формалізовано та заповнено `summary.mass_changes` у `subqueues/changes.json` і додано опціональне поле `subqueues.mass_changes` у `display/summary.json`; раніше — похідний канал `display/{today,tomorrow,summary}`, `stats/monthly`, архівні ключі `stats/weekly/<YYYY-WNN>`, `stats/monthly/<YYYY-MM>` із канонічним `sha256` та опціональні nullable-поля `gpv.houses_by_subqueue` і `gpv.days[].hours_by_subqueue` у `stats/weekly` і `stats/monthly`). Поле `data_contract` у `schemas/manifest.schema.json` опціональне для зворотної сумісності. `major` збільшується лише за несумісних змін, `minor` — за сумісних доповнень.

---

## 9. Сигнальний файл (`status/unrecognized-addresses.json`)

Схема: `schemas/unrecognized-addresses.schema.json`.

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-11-28T06:30:00+02:00",
  "items": [
    {
      "settlement_id": "UA68040390130030445",
      "settlement": "с. Воронківці",
      "raw_street": "вул. Невідома",
      "example_houses": ["5"],
      "first_seen_at": "2026-11-20T10:00:00+02:00",
      "last_seen_at": "2026-11-28T06:30:00+02:00",
      "occurrences": 7
    }
  ]
}
```

---

## 9.1. Аналітика відключень (`stats/daily.json`, `stats/weekly.json`, `stats/monthly.json`)

Схеми: `schemas/stats-daily.schema.json`, `schemas/stats-weekly.schema.json` та `schemas/stats-monthly.schema.json`.

```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "date": "2026-12-01",
  "generated_at": "2026-12-02T00:03:12+02:00",
  "finalized_at": "2026-12-02T00:03:12+02:00",
  "revision": 1,
  "status": "ok",
  "is_final": true,
  "emergency": {
    "data_available": true,
    "coverage": "complete",
    "observed_until_at": "2026-12-01T23:00:10+02:00",
    "events_count": 12,
    "canceled_count": 0,
    "affected_settlements": 12,
    "unique_streets": 74,
    "unique_houses": 1166,
    "house_outage_occurrences": 1166,
    "streets_without_house_numbers": 0,
    "has_open_ended_events": true,
    "open_ended_events_count": 1,
    "open_ended_unique_houses": 18,
    "estimated_open_ended_house_hours": 36.0,
    "avg_hours_per_house": 4.2,
    "max_hours": 6.0,
    "max_hours_settlement": "с. Іршики",
    "active_window_hours": 7.3,
    "total_house_hours": 4897.2,
    "affected_addresses_pct": 8.0,
    "telemetry_issues_count": 0,
    "by_settlement": [],
    "summary_text": "Аварійні за 01.12.2026: 12 н.п., 74 вулиці, 1 166 будинків; підтверджено в середньому 4.2 год без світла (+ 1 незакрита подія без часу завершення)."
  },
  "planned": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "observed_until_at": "2026-12-01T21:20:08+02:00",
    "events_count": 11,
    "canceled_count": 0,
    "affected_settlements": 10,
    "unique_streets": 26,
    "unique_houses": 538,
    "house_outage_occurrences": 538,
    "streets_without_house_numbers": 1,
    "has_open_ended_events": false,
    "open_ended_events_count": 0,
    "open_ended_unique_houses": 0,
    "estimated_open_ended_house_hours": 0.0,
    "avg_hours_per_house": 8.0,
    "max_hours": 8.0,
    "max_hours_settlement": "м. Старокостянтинів",
    "active_window_hours": 8.0,
    "total_house_hours": 4304.0,
    "affected_addresses_pct": 3.7,
    "telemetry_issues_count": 0,
    "by_settlement": [],
    "summary_text": "Планові за 01.12.2026 (зафіксовано до закриття доби): 10 н.п., 26 вулиць, 538 будинків (+ 1 вулиця без номерів); тривалість 8.0 год."
  },
  "gpv": {
    "data_available": true,
    "coverage": "complete",
    "canceled": false,
    "source_slice_status": "updated",
    "duration_semantics": "wall_clock_capsules_30m",
    "revision": 2,
    "avg_outage_hours": 7.5,
    "min_outage_hours": 7.5,
    "max_outage_hours": 7.5,
    "by_subqueue": {
      "1.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "1.2": { "outage_hours": 7.5, "light_hours": 16.5 },
      "2.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "2.2": { "outage_hours": 7.5, "light_hours": 16.5 },
      "3.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "3.2": { "outage_hours": 7.5, "light_hours": 16.5 },
      "4.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "4.2": { "outage_hours": 7.5, "light_hours": 16.5 },
      "5.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "5.2": { "outage_hours": 7.5, "light_hours": 16.5 },
      "6.1": { "outage_hours": 7.5, "light_hours": 16.5 },
      "6.2": { "outage_hours": 7.5, "light_hours": 16.5 }
    },
    "affected_houses": 14654,
    "total_house_hours": 109905.0,
    "avg_hours_per_house": 7.5,
    "registry_reference_version": "2026-12-01",
    "telemetry_issues_count": 0,
    "summary_text": "ГПВ за 01.12.2026 (ред. №2): у середньому 7.5 капсуло-год без світла (від 7.5 до 7.5 по підчергах)."
  },
  "combined": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "total_registry_houses": 14654,
    "affected_houses": 14654,
    "affected_addresses_pct": 100.0,
    "total_house_hours": 115200.5,
    "avg_hours_per_house": 7.86,
    "overlap_house_hours": 3905.7,
    "unmatched_event_houses": 42,
    "registry_reference_version": "2026-12-01",
    "by_okruh": [
      {
        "okruh_id": "city_center",
        "okruh_name": "м. Старокостянтинів",
        "total_houses": 8200,
        "affected_houses": 8200,
        "affected_addresses_pct": 100.0,
        "total_house_hours": 64200.0,
        "avg_hours_per_house": 7.83
      }
    ],
    "unmatched_by_street": [],
    "summary_text": "Сукупно за 01.12.2026: 14 654 з 14 654 будинків (100.0%) зачеплено; 115 200.5 будинко-год (у т.ч. перетин 3 905.7 будинко-год)."
  }
}
```

```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "iso_week": "2026-W49",
  "period": {
    "from": "2026-11-30",
    "to": "2026-12-06",
    "covered_days": 7,
    "expected_days": 7,
    "missing_days": [],
    "recompute_frozen": false
  },
  "generated_at": "2026-12-07T00:03:15+02:00",
  "finalized_at": "2026-12-07T00:03:15+02:00",
  "revision": 1,
  "status": "ok",
  "emergency": {
    "data_available": true,
    "coverage": "complete",
    "events_count": 38,
    "canceled_count": 2,
    "affected_settlements": 24,
    "unique_houses_week": 1840,
    "house_outage_occurrences": 2615,
    "total_house_hours": 11240.5,
    "avg_hours_per_affected_house": 6.1,
    "open_ended_events_count": 1,
    "estimated_open_ended_house_hours": 36.0,
    "affected_addresses_pct": 12.6,
    "telemetry_issues_count": 0,
    "peak_day": { "date": "2026-12-02", "unique_houses": 1166, "total_house_hours": 4897.2 },
    "top_settlements": [],
    "days": [
      { "date": "2026-11-30", "data_available": true, "events_count": 0, "unique_houses": 0, "avg_hours_per_house": 0.0, "total_house_hours": 0.0 }
    ],
    "summary_text": "Аварійні за тиждень 30.11–06.12.2026: 38 подій у 24 н.п., зачеплено 1 840 унікальних будинків (11 240.5 будинко-годин)."
  },
  "planned": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "events_count": 41,
    "canceled_count": 1,
    "affected_settlements": 19,
    "unique_houses_week": 1320,
    "house_outage_occurrences": 1790,
    "total_house_hours": 13680.0,
    "avg_hours_per_affected_house": 10.4,
    "open_ended_events_count": 0,
    "estimated_open_ended_house_hours": 0.0,
    "affected_addresses_pct": 9.0,
    "telemetry_issues_count": 0,
    "peak_day": { "date": "2026-12-02", "unique_houses": 538, "total_house_hours": 4304.0 },
    "top_settlements": [],
    "days": [],
    "summary_text": "Планові за тиждень 30.11–06.12.2026 (зафіксовано до закриття діб): 41 робота у 19 н.п., 1 320 унікальних будинків."
  },
  "gpv": {
    "data_available": true,
    "coverage": "complete",
    "duration_semantics": "wall_clock_capsules_30m",
    "covered_days": 7,
    "avg_daily_outage_hours": 7.2,
    "total_hours_by_subqueue": {
      "1.1": 50.5,
      "1.2": 50.5,
      "2.1": 50.5,
      "2.2": 50.5,
      "3.1": 50.5,
      "3.2": 50.5,
      "4.1": 50.5,
      "4.2": 50.5,
      "5.1": 50.5,
      "5.2": 50.5,
      "6.1": 50.5,
      "6.2": 50.5
    },
    "houses_by_subqueue": {
      "1.1": 1240,
      "1.2": 1185,
      "2.1": 1310,
      "2.2": 1205,
      "3.1": 1290,
      "3.2": 1150,
      "4.1": 1270,
      "4.2": 1260,
      "5.1": 1215,
      "5.2": 1245,
      "6.1": 1200,
      "6.2": 1190
    },
    "days": [
      {
        "date": "2026-11-30",
        "data_available": true,
        "canceled": false,
        "avg_outage_hours": 7.2,
        "hours_by_subqueue": {
          "1.1": 6.5, "1.2": 7.0, "2.1": 7.5, "2.2": 8.0,
          "3.1": 6.0, "3.2": 7.5, "4.1": 7.0, "4.2": 7.5,
          "5.1": 8.0, "5.2": 6.5, "6.1": 7.5, "6.2": 7.4
        }
      }
    ],
    "affected_houses_week": 14654,
    "total_house_hours": 740027.0,
    "avg_hours_per_affected_house": 50.5,
    "registry_reference_version": "2026-12-01",
    "telemetry_issues_count": 0,
    "summary_text": "ГПВ за тиждень 30.11–06.12.2026: у середньому 7.2 капсуло-год/добу по громаді."
  },
  "combined": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "total_registry_houses": 14654,
    "affected_houses_week": 14654,
    "affected_addresses_pct": 100.0,
    "total_house_hours": 755120.5,
    "avg_hours_per_affected_house": 51.53,
    "overlap_house_hours": 9827.0,
    "unmatched_event_houses": 118,
    "registry_reference_version": "2026-12-01",
    "by_okruh": [
      {
        "okruh_id": "city_center",
        "okruh_name": "м. Старокостянтинів",
        "total_houses": 8200,
        "affected_houses": 8200,
        "affected_addresses_pct": 100.0,
        "total_house_hours": 421000.0,
        "avg_hours_per_house": 51.34
      }
    ],
    "unmatched_by_street": [],
    "summary_text": "Сукупно за тиждень 30.11–06.12.2026: 14 654 з 14 654 будинків (100.0%) зачеплено; 755 120.5 будинко-год."
  }
}
```

### 9.1.0. Місячна аналітика (`stats/monthly.json`)

**Статус, редакції та готовність (для `weekly` і `monthly`).** `status: "ok"` ставиться лише за повного календарного періоду з `combined.data_available: true` (див. `src/core/stats_readiness.py`); частковий період → `status: "waiting"` і валідний для гейту. `revision` починається з `1` і збільшується на `1` лише за семантичної зміни payload порівняно з наявним архівом (порівняння ігнорує `generated_at`, `finalized_at` і сам `revision`); повторна збірка з лише новими часовими мітками не переписує архів і не змінює `revision`; заморожений архів (`period.recompute_frozen: true`) не переписується ніколи. Гейт (`validate_weekly_stats` / `validate_monthly_stats`) додатково звіряє календарні межі й `expected_days`, `missing_days`, 4–6 неперервних `weeks[]` із сумами та узгодженість середніх/часток із сумами (паритет із Publisher gate).

Схема: [`schemas/stats-monthly.schema.json`](../schemas/stats-monthly.schema.json).

```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "month": "2026-12",
  "period": {
    "from": "2026-12-01",
    "to": "2026-12-31",
    "covered_days": 31,
    "expected_days": 31,
    "missing_days": [],
    "recompute_frozen": true
  },
  "generated_at": "2027-01-01T00:03:30+02:00",
  "finalized_at": "2027-01-01T00:03:30+02:00",
  "revision": 1,
  "status": "ok",
  "weeks": [
    {
      "from": "2026-12-01",
      "to": "2026-12-06",
      "covered_days": 6,
      "expected_days": 6,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.5,
      "gpv_avg_daily_outage_hours": 7.2
    },
    {
      "from": "2026-12-07",
      "to": "2026-12-13",
      "covered_days": 7,
      "expected_days": 7,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.8,
      "gpv_avg_daily_outage_hours": 7.4
    },
    {
      "from": "2026-12-14",
      "to": "2026-12-20",
      "covered_days": 7,
      "expected_days": 7,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.6,
      "gpv_avg_daily_outage_hours": 7.3
    },
    {
      "from": "2026-12-21",
      "to": "2026-12-27",
      "covered_days": 7,
      "expected_days": 7,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.4,
      "gpv_avg_daily_outage_hours": 7.1
    },
    {
      "from": "2026-12-28",
      "to": "2026-12-31",
      "covered_days": 4,
      "expected_days": 4,
      "coverage": "complete",
      "combined_avg_daily_hours_per_affected_house": 7.2,
      "gpv_avg_daily_outage_hours": 7.0
    }
  ],
  "emergency": {
    "data_available": true,
    "coverage": "complete",
    "events_count": 42,
    "canceled_count": 2,
    "affected_settlements": 14,
    "unique_houses_month": 5120,
    "house_outage_occurrences": 9410,
    "total_house_hours": 32410.5,
    "avg_hours_per_affected_house": 6.3,
    "open_ended_events_count": 0,
    "estimated_open_ended_house_hours": 0.0,
    "affected_addresses_pct": 34.4,
    "telemetry_issues_count": 0,
    "peak_day": {
      "date": "2026-12-15",
      "unique_houses": 1420,
      "total_house_hours": 5412.0
    },
    "top_settlements": [
      {
        "settlement_id": "UA68040390010018125",
        "settlement": "м. Старокостянтинів",
        "events_count": 19,
        "unique_houses_month": 3100,
        "total_house_hours": 19820.0
      }
    ],
    "days": [
      {
        "date": "2026-12-01",
        "data_available": true,
        "events_count": 2,
        "unique_houses": 410,
        "avg_hours_per_house": 3.2,
        "total_house_hours": 1312.0
      }
    ],
    "summary_text": "Аварійні за місяць 01–31.12.2026: 42 подій у 14 н.п., зачеплено 5 120 унікальних будинків (32410.5 будинко-годин)."
  },
  "planned": {
    "data_available": true,
    "coverage": "state_at_rollover",
    "events_count": 28,
    "canceled_count": 1,
    "affected_settlements": 11,
    "unique_houses_month": 2890,
    "house_outage_occurrences": 4120,
    "total_house_hours": 18240.0,
    "avg_hours_per_affected_house": 6.3,
    "open_ended_events_count": 0,
    "estimated_open_ended_house_hours": 0.0,
    "affected_addresses_pct": 19.4,
    "telemetry_issues_count": 0,
    "peak_day": {
      "date": "2026-12-10",
      "unique_houses": 720,
      "total_house_hours": 2880.0
    },
    "top_settlements": [],
    "days": [
      {
        "date": "2026-12-01",
        "data_available": true,
        "events_count": 1,
        "unique_houses": 120,
        "avg_hours_per_house": 4.0,
        "total_house_hours": 480.0
      }
    ],
    "summary_text": "Планові за місяць 01–31.12.2026 (зафіксовано до закриття діб): 28 подій у 11 н.п., зачеплено 2 890 унікальних будинків (18240.0 будинко-годин)."
  },
  "gpv": {
    "data_available": true,
    "coverage": "complete",
    "duration_semantics": "wall_clock_capsules_30m",
    "covered_days": 31,
    "avg_daily_outage_hours": 7.2,
    "total_hours_by_subqueue": {
      "1.1": 223.0, "1.2": 221.5, "2.1": 224.0, "2.2": 222.0,
      "3.1": 223.5, "3.2": 221.0, "4.1": 222.5, "4.2": 223.0,
      "5.1": 224.0, "5.2": 222.5, "6.1": 221.5, "6.2": 223.5
    },
    "houses_by_subqueue": {
      "1.1": 1240, "1.2": 1185, "2.1": 1310, "2.2": 1205,
      "3.1": 1290, "3.2": 1150, "4.1": 1270, "4.2": 1260,
      "5.1": 1215, "5.2": 1245, "6.1": 1300, "6.2": 1280
    },
    "days": [
      {
        "date": "2026-12-01",
        "data_available": true,
        "canceled": false,
        "avg_outage_hours": 7.2,
        "hours_by_subqueue": {
          "1.1": 6.5, "1.2": 7.0, "2.1": 7.5, "2.2": 8.0,
          "3.1": 6.0, "3.2": 7.5, "4.1": 7.0, "4.2": 7.5,
          "5.1": 8.0, "5.2": 6.5, "6.1": 7.5, "6.2": 7.4
        }
      }
    ],
    "affected_houses_month": 14884,
    "total_house_hours": 3322108.0,
    "avg_hours_per_affected_house": 223.2,
    "registry_reference_version": "2026-12-18",
    "telemetry_issues_count": 0,
    "summary_text": "ГПВ за місяць 01–31.12.2026: у середньому 7.2 капсуло-год/добу по громаді (31/31 діб)."
  },
  "combined": {
    "data_available": true,
    "coverage": "complete",
    "total_registry_houses": 14884,
    "affected_houses_month": 14884,
    "affected_addresses_pct": 100.0,
    "total_house_hours": 3354120.5,
    "avg_hours_per_affected_house": 225.3,
    "avg_daily_hours_per_affected_house": 7.3,
    "overlap_house_hours": 18638.0,
    "unmatched_event_houses": 142,
    "registry_reference_version": "2026-12-18",
    "by_okruh": [
      {
        "okruh_id": "city_center",
        "okruh_name": "м. Старокостянтинів",
        "total_houses": 6277,
        "affected_houses": 6277,
        "affected_addresses_pct": 100.0,
        "total_house_hours": 1412325.0,
        "avg_hours_per_house": 225.0
      }
    ],
    "unmatched_by_street": [],
    "summary_text": "Сукупно за місяць 01–31.12.2026: 14 884 з 14 884 будинків (100.0%) зачеплено; 3354120.5 будинко-год."
  }
}
```

**Життєвий цикл місяця.** `archive/stats/monthly/YYYY-MM.json` для останнього завершеного місяця створюється одразу як чернетка, навіть якщо місяць неповний: неповна чернетка має `status: "waiting"` і `period.recompute_frozen: false`, автоматично перезбирається при появі нових сирих діб і не оновлює вітрину `stats/monthly.json`. Вітрина місяця формується лише для повного непошкодженого місяця, готового до публікації (`status: "ok"`, `covered_days == expected_days`, `missing_days == []`, `combined.data_available: true`). На дату завершення `monthly_completion_deadline = перше число наступного місяця + retention.monthly_completion_grace_days` (типово 7 днів) неповний місяць заморожується (`recompute_frozen: true`, `status: "waiting"`) без вітрини; після дедлайну новий неповний архів із нуля не створюється (bootstrap-tail guard, див. `docs/21` §6.6). `revision` місячного архіву змінюється за тими самими правилами, що й тижневого, включно з чернетками. Захист сирих архівів, телеметрії та знімків `subqueues` попереднього місяця діє до `monthly_completion_deadline` навіть за відсутності чернетки. Ручний бекфіл: `python -m src.runners.run_daily_rollover --month YYYY-MM` (або `workflow_dispatch.inputs.month` у `.github/workflows/daily-rollover.yml`) — для старіших місяців лише архів, для останнього завершеного також вітрина (якщо місяць готовий) і оновлення `status/stats.json.details.monthly_digest`; у stdout JSON повертається `skipped_reason`. Неповний тиждень (`status: "waiting"`) не перезаписує наявну готову вітрину `stats/weekly.json` (`status: "ok"`).

### 9.1.1. Операційна аналітика кронів (`stats/ops-weekly.json`)

Схема: [`schemas/stats-ops-weekly.schema.json`](../schemas/stats-ops-weekly.schema.json).

```json
{
  "schema_version": "1.0",
  "community_id": "UA68040390000011141",
  "iso_week": "2026-W51",
  "period": {
    "from": "2026-12-14",
    "to": "2026-12-20",
    "covered_days": 7,
    "expected_days": 7,
    "missing_days": []
  },
  "generated_at": "2026-12-21T00:03:20+02:00",
  "finalized_at": "2026-12-21T00:03:20+02:00",
  "status": "ok",
  "telemetry_days": 7,
  "telemetry_records": 211,
  "triggers": {
    "schedule": 18,
    "workflow_dispatch": 193
  },
  "contours": [
    {
      "contour": "emergency",
      "total_runs": 92,
      "changed_runs": 54,
      "error_runs": 0,
      "attention_runs": 0,
      "useful_pct": 58.7
    }
  ],
  "collisions": [],
  "outages": [
    {
      "dataset": "emergency",
      "events_analyzed": 35,
      "events_with_lag": 35,
      "median_lag_minutes": 16.4,
      "max_lag_minutes": 180.0
    }
  ],
  "gpv": {
    "days_analyzed": 7,
    "revisions_analyzed": 21,
    "earliest_tomorrow_hhmm": "20:01",
    "median_tomorrow_hhmm": "21:30",
    "latest_tomorrow_hhmm": "23:30"
  },
  "recommendations": [],
  "summary_text": "Операційний звіт за тиждень 14–20.12.2026: 211 запусків (7/7 діб), 0 колізій."
}
```

### 9.2. Довідник «адреса → підчерга» (`subqueues/*`, `status/subqueues-*.json`)

Схеми [`schemas/subqueue-tree.schema.json`](../schemas/subqueue-tree.schema.json), [`schemas/subqueue-registry.schema.json`](../schemas/subqueue-registry.schema.json), [`schemas/subqueue-changes.schema.json`](../schemas/subqueue-changes.schema.json), [`schemas/subqueue-state.schema.json`](../schemas/subqueue-state.schema.json), [`schemas/subqueue-review.schema.json`](../schemas/subqueue-review.schema.json) та [`schemas/subqueue-excluded.schema.json`](../schemas/subqueue-excluded.schema.json) описують ізольований довідник підчерг, його внутрішній стан, ручну чергу й журнал відсіяних токенів:

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "reference_version": "2026-11-23",
  "source_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "counts": { "settlements": 67, "streets": 699, "addresses": 14508 },
  "administrative_center": {
    "settlement_id": "UA68040390010084208",
    "settlement": "м. Старокостянтинів",
    "streets": {
      "вул. Авіаторів": {
        "street_id": "st-a1b2c3d4",
        "aliases": [],
        "houses": {
          "28": ["2.1", "2.2", "4.1"],
          "28 кв.2": ["2.1"],
          "28 блок 62": ["2.1"]
        }
      }
    }
  },
  "starostynski_okruhy": [
    {
      "okruh_id": "okr-babine",
      "settlements": [
        {
          "settlement_id": "UA68040390030011223",
          "settlement": "с. Бабине",
          "streets": {
            "вул. Івана Богуна": {
              "street_id": "st-e5f60718",
              "aliases": [],
              "houses": { "10": ["1.1"] }
            }
          }
        }
      ]
    }
  ]
}
```

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "reference_version": "2026-11-23",
  "source_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "source": {
    "url": "https://hoe.com.ua/Content/Uploads/GPV6/xls/file.xlsx",
    "filename": "Черги_на_відключення_Старокостянтинівський_РЕМ_23112026.xlsx",
    "reference_version": "2026-11-23"
  },
  "counts": { "addresses": 14508, "multi_subqueue": 96 },
  "items": [
    {
      "address_key": "UA68040390010084208|st-a1b2c3d4|2 блок 4",
      "settlement_id": "UA68040390010084208",
      "settlement": "м. Старокостянтинів",
      "street_id": "st-a1b2c3d4",
      "id_derivation": { "settlement_id": "UA68040390010084208", "key_at_creation": "вул. Ессенська" },
      "canonical_street": "вул. Ессенська",
      "aliases": [],
      "street_match": "exact",
      "house_key": "2 блок 4",
      "raw_house": "2 б.4",
      "base_house": "2",
      "kind": "block",
      "subqueues": ["3.2"],
      "source_rows": [1770]
    }
  ]
}
```

```json
{
  "schema_version": "1.0",
  "status": "ok",
  "community_id": "UA68040390000011141",
  "generated_at": "2026-12-02T14:48:05+02:00",
  "latest_reference_version": "2026-12-01",
  "retention_policy": { "window_days": 30, "pinned_latest_batch_if_stale": true },
  "summary": {
    "total_events": 2,
    "subqueue_changed": 1,
    "added": 1,
    "removed": 0,
    "street_renamed": 0,
    "mass_changes": [
      {
        "reference_version": "2026-12-22",
        "detected_at": "2026-12-22T14:48:05+02:00",
        "settlement_id": "UA68040390220012345",
        "settlement": "с. Загірне",
        "old_subqueues": ["2.1"],
        "new_subqueues": ["3.1"],
        "changed_count": 42,
        "total_addresses": 42
      }
    ]
  },
  "items": [
    {
      "change_id": "chg-20261201-sta1b2c3d4-15",
      "detected_at": "2026-12-01T14:48:05+02:00",
      "reference_version": "2026-12-01",
      "previous_reference_version": "2026-11-23",
      "change_type": "subqueue_changed",
      "settlement_id": "UA68040390010084208",
      "settlement": "м. Старокостянтинів",
      "street_id": "st-a1b2c3d4",
      "street": "вул. Миру",
      "house": "15",
      "old_subqueues": ["5.1"],
      "new_subqueues": ["4.2"]
    }
  ]
}
```

> **Правило агрегації `summary.mass_changes`:** події `change_type = "subqueue_changed"` у межах однієї хвилі `reference_version` групуються за `(settlement_id, old_subqueues, new_subqueues)`. Група потрапляє до `summary.mass_changes`, якщо змінено **`≥ 10` адрес** або **`≥ 50 %` адрес н.п.** (за умови `total_addresses ≥ 3`). Список перераховується під час кожного оновлення та при обрізанні історії в `run_daily_rollover`.

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-02T14:48:05+02:00",
  "last_xlsx_sha256": "3e1098b3f7907c809bb1f11bdd5371b09aae4620f8228e900dfb6e4b7e835abf",
  "last_reference_version": "2026-11-23",
  "etag": null,
  "last_modified": null,
  "street_registry": {
    "st-a1b2c3d4": {
      "settlement_id": "UA68040390010084208",
      "key_at_creation": "вул. Ессенська",
      "current_key": "вул. Ессенська",
      "aliases": [],
      "created_at": "2026-12-02T14:48:05+02:00"
    }
  },
  "missing_houses": {
    "UA68040390010084208|st-a1b2c3d4|99": {
      "miss_count": 1,
      "first_missing_at": "2026-12-02T14:48:05+02:00",
      "last_payload": { "house_key": "99", "raw_house": "99", "kind": "house", "subqueues": ["3.2"] }
    }
  },
  "renamed_streets": []
}
```

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-02T14:48:05+02:00",
  "reference_version": "2026-11-23",
  "counts": { "total": 1, "by_reason": { "ambiguous_in_rem": 1 } },
  "items": [
    {
      "reason": "ambiguous_in_rem",
      "settlement_id": "UA68040390250049887",
      "settlement": "с. Залісся",
      "raw_street": "вул. Лугова",
      "sample_houses": ["1", "3"],
      "source_rows": [412],
      "fix_template": {
        "type": "profile_or_exclusion",
        "target_file": "data/reference/community-profile.json",
        "hint": "Перевірити належність до с. Залісся Старокостянтинівської громади"
      }
    }
  ]
}
```

```json
{
  "schema_version": "1.0",
  "updated_at": "2026-12-02T14:48:05+02:00",
  "reference_version": "2026-11-23",
  "counts": { "total": 1, "by_reason": { "garage": 1 } },
  "items": [
    {
      "reason": "garage",
      "settlement_id": "UA68040390010084208",
      "settlement": "м. Старокостянтинів",
      "raw_street": "вул. Залізнична",
      "raw_token": "4гараж",
      "first_seen_at": "2026-12-02T14:48:05+02:00",
      "last_seen_at": "2026-12-02T14:48:05+02:00",
      "count": 1
    }
  ]
}
```

---

## 9.2. Канал для табло дисплея (`display/today.json`, `display/tomorrow.json`, `display/summary.json`)

Похідний zero-HTTP канал (ADR-011), що оновлюється in-process перед `refresh_manifest()`. Схеми: `schemas/display-outages.schema.json` і `schemas/display-summary.schema.json`.

### `display/today.json` / `display/tomorrow.json`

```json
{
  "schema_version": "1.0",
  "dataset": "display",
  "slice": "today",
  "date": "2026-12-25",
  "generated_at": "2026-12-25T16:20:49+02:00",
  "last_change_at": "2026-12-25T16:20:49+02:00",
  "sources_checked_at": {
    "emergency": "2026-12-25T16:02:32+02:00",
    "planned": "2026-12-25T16:20:49+02:00"
  },
  "status": "ok",
  "counts": {
    "total_events": 1,
    "emergency_active": 0,
    "planned_active": 0,
    "upcoming": 0,
    "completed": 1,
    "settlements": 1,
    "houses": 5
  },
  "sections": [
    {
      "unit_type": "starostynskyi_okrug",
      "okrug_id": "velykocherniatynskyi",
      "name": "Великочернятинський старостинський округ",
      "settlements": [
        {
          "settlement_id": "UA68040390390071245",
          "name": "с. Малий Чернятин",
          "events": [
            {
              "id": "pl-UA68040390390071245-20261225T0900-556778",
              "kind": "planned",
              "state": "completed",
              "is_overdue": false,
              "starts_at": "2026-12-25T09:00:00+02:00",
              "ends_at": "2026-12-25T16:00:00+02:00",
              "resolved_at": "2026-12-25T16:20:49+02:00",
              "changed_at": "2026-12-25T16:20:49+02:00",
              "last_change_type": "state_changed",
              "streets": [
                {
                  "name": "вул. Центральна",
                  "houses_count": 5
                }
              ]
            }
          ]
        }
      ]
    }
  ]
}
```

### `display/summary.json`

```json
{
  "schema_version": "1.0",
  "dataset": "display",
  "slice": "summary",
  "date": "2026-12-25",
  "generated_at": "2026-12-25T16:20:49+02:00",
  "status": "ok",
  "outages_today": {
    "emergency_active": 0,
    "planned_active": 0,
    "upcoming": 0,
    "completed": 1,
    "settlements": 1,
    "houses": 5,
    "has_overdue": false,
    "last_change_at": "2026-12-25T16:20:49+02:00"
  },
  "gpv": {
    "today": {
      "date": "2026-12-25",
      "status": "waiting",
      "revision": 0,
      "updated_at": "2026-12-25T00:03:29+02:00",
      "has_outages": false,
      "intervals": {
        "1.1": [],
        "1.2": [],
        "2.1": [],
        "2.2": [],
        "3.1": [],
        "3.2": [],
        "4.1": [],
        "4.2": [],
        "5.1": [],
        "5.2": [],
        "6.1": [],
        "6.2": []
      },
      "hours_by_subqueue": {
        "1.1": 0.0,
        "1.2": 0.0,
        "2.1": 0.0,
        "2.2": 0.0,
        "3.1": 0.0,
        "3.2": 0.0,
        "4.1": 0.0,
        "4.2": 0.0,
        "5.1": 0.0,
        "5.2": 0.0,
        "6.1": 0.0,
        "6.2": 0.0
      }
    },
    "tomorrow": {
      "date": "2026-12-26",
      "status": "waiting",
      "revision": 0,
      "updated_at": "2026-12-25T00:03:29+02:00",
      "has_outages": false,
      "max_hours": 0.0
    }
  },
  "yesterday": {
    "date": "2026-12-24",
    "emergency_events": 8,
    "planned_events": 0,
    "affected_houses": 262,
    "affected_pct": 1.8,
    "gpv_avg_hours": 0.0,
    "combined_avg_hours": 11.5,
    "max_outage_hours": 11.5,
    "top_settlement": {
      "name": "с. Драчі",
      "events": 2,
      "houses": 125,
      "max_hours": 11.5
    }
  },
  "subqueues": {
    "reference_version": "2026-12-22",
    "addresses_total": 14887,
    "last_batch_changes": 42,
    "mass_changes": [
      {
        "reference_version": "2026-12-22",
        "detected_at": "2026-12-22T14:48:05+02:00",
        "settlement_id": "UA68040390220012345",
        "settlement": "с. Загірне",
        "old_subqueues": ["2.1"],
        "new_subqueues": ["3.1"],
        "changed_count": 42,
        "total_addresses": 42
      }
    ]
  },
  "health": {
    "state": "ok",
    "checked_at": "2026-12-25T16:20:49+02:00",
    "stale_contours": []
  }
}
```

---

## 10. Формат і сумісність (`schema_version`)

- `schema_version` (`"1.0"`) — технічна позначка структури JSON-файлу (не є версією самого парсера чи релізу).
- Несумісна зміна контракту збільшує перше число (`MAJOR`); сумісне доповнення — друге (`MINOR`).
- Зміни формату супроводжуються оновленням `schemas/` і записом у [`CHANGELOG.md`](../CHANGELOG.md).
- Схеми з `additionalProperties: false` є контрактом **виробника** (строга валідація на виході парсера); споживач має ігнорувати незнайомі нові поля при `MINOR`-доповненнях.

---

## 11. Retention (деталі — `docs/08`)

| Рівень | Шлях | Строк |
|---|---|---|
| Вітрина | `emergency/`, `planned/`, `gpv/`, `status/` | постійно |
| Контроль | `operational/` | 10 днів |
| Архів | `archive/` | 35 днів (місячні `archive/stats/monthly/` — 14 міс.; дані попереднього місяця захищені до `monthly_completion_deadline`) |
| Довідники | `reference/` | безстроково |

---

## 12. Валідація

Усі вихідні файли проходять валідацію за відповідною схемою з `schemas/` (`docs/09`).
Схеми — нормативні; при розбіжності docs і схеми пріоритет має схема.

---

## 13. Статус контрактів (`canonical`)

> Усі **20 JSON Schema** (`address-slice`, `gpv-slice`, `status`, `unrecognized-addresses`, `manifest`, `stats-{daily,weekly,monthly,ops-weekly}`, `subqueue-{tree,registry,changes,state,review,excluded}`, `display-{outages,summary}`, `community-profile`, `address-rules`, `exclusions`) та всі процеси й терміни в `terminology/terms.yaml` (включно з `process.subqueues_sync` → [`run_subqueues_sync.py`](../src/runners/run_subqueues_sync.py)) мають статус **`canonical`**.
