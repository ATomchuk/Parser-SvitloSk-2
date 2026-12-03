# 00. Glossary and core concepts

> **Informative translation; the Ukrainian version prevails.** Source:
> [`docs/00-glossary-and-concepts.md`](../00-glossary-and-concepts.md). Generated/derived per ADR-010.

This document fixes the project's single terminology. All other `docs/` documents use these terms
without redefining them. The machine-readable registry is
[`terminology/terms.yaml`](../../terminology/terms.yaml); the derived guide is
[`docs/14`](../14-terminology.md).

---

## 1. Subject domain

| Term | Definition |
|---|---|
| **Hromada** | Starokostiantyniv urban territorial hromada, KATOTTG code `UA68040390000011141`; 67 settlements. |
| **REM** | Regional electric networks. `RemId=12` is the Starokostiantyniv REM, which merged the former Teofipol, Krasyliv, Starosyniava and Starokostiantyniv REMs. |
| **GPV** | Hourly outage schedule; 12 subqueues (`1.1`–`6.2`). GPV slices contain no addresses; the address-to-subqueue mapping lives in the separate `subqueues` directory ([ADR-009](../adr/0001-architecture-and-owner-decisions.md)). |
| **Subqueue** | One of the 12 GPV units: `1.1, 1.2, 2.1, 2.2, 3.1, 3.2, 4.1, 4.2, 5.1, 5.2, 6.1, 6.2`. |
| **Capsule** | A 30-minute slot of the day; 48 capsules from `00:00` to `24:00`. |
| **`grid_48`** | A string of exactly 48 `[01]` characters: `1` means power on, `0` means outage. |
| **`intervals`** | A list of outage intervals derived from `grid_48`. |
| **Delta block** | A GPV message "Additional outage hours" that overlays extra `0` capsules on the current schedule. |
| **Cemented past** | Rule: an intraday update `(updated from HH:MM)` does not change capsules before `T_eff`. |

## 2. Data and slices

| Term | Definition |
|---|---|
| **Slice** | A dataset for a specific calendar day: `today`, `tomorrow` or `upcoming` (horizon). |
| **Daily snapshot** | Accumulative `today.json`: all events of the day are kept until 24:00; only `state` changes. |
| **D+7 horizon** | Planned events are requested and stored from `D+2` to `D+7` in `upcoming.json`. |
| **Daily rollover** | Rotation at `00:03`: archive `D-1`, `tomorrow → today`, `upcoming → tomorrow`, reset GPV tomorrow. |
| **provenance** | Address origin: raw source text plus applied rules (`transformations[]`). |
| **`subqueues` directory** | Isolated dataset `data/subqueues/{tree,registry,changes}.json` mapping residential addresses to GPV subqueues; the v1 source is the official XLSX "Черги на відключення" ([ADR-009](../adr/0001-architecture-and-owner-decisions.md)). |
| **`stats`** | Derived daily/weekly outage analytics (`data/stats/{daily,weekly}.json`) computed from existing slices and archives; no new HTTP requests. |
| **replay** | Recomputing a day from stored raw revisions (`operational/raw`, `operational/revisions`). |

## 3. Identity and states

| Term | Definition |
|---|---|
| **`event_id`** | Current canonical event identifier; normally stable, changes only on merge/split (old value → `previous_ids`). |
| **`event_uid`** | Immutable primary identifier assigned at first observation; kept forever. |
| **`previous_ids`** | History of technical event keys (rename audit). |
| **`state`** | Event lifecycle state: `upcoming, active, completed, restored, canceled`. |
| **`is_overdue`** | Flag "runs past the estimated time but is still on the REM board" (only for `active`). |
| **`address_status`** | Address state: `verified, unverified_street, ambiguous_range, moved`. |

## 4. Contours and operations

| Term | Definition |
|---|---|
| **Contour** | An independent executor with its own cron and files. Current: `emergency, planned, gpv-today, gpv-tomorrow, rollover`; target (+2 per `docs/17`): `subqueues-sync`, `stats`. |
| **Sovereign status** | A separate `data/status/<contour>.json` written only by that contour (no conflicts). |
| **Self-healing** | Any runner catches up a missed daily rollover before doing its work. |
| **Watchdog** | Hourly status freshness check; opens an Issue/notification when data is stale. |
| **Spike** | A short study of the primary source before implementation (see `docs/02` §7). |
