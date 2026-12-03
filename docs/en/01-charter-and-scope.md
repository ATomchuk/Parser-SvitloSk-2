# 01. Charter and project scope

> **Informative translation; the Ukrainian version prevails.** Source:
> [`docs/01-charter-and-scope.md`](../01-charter-and-scope.md). Generated/derived per ADR-010.

## 1. General information

- **Name:** Parser-SvitloSk 2.
- **Type:** an open, independent system for collecting and structuring electricity supply data.
- **Hromada:** Starokostiantyniv urban territorial hromada (`UA68040390000011141`), 67 settlements.
- **Primary source:** the official website of JSC "Khmelnytskoblenergo" (`hoe.com.ua`).
- **Consumers:** the SvitloSk application and any civic services.

## 2. Problem

The distribution company's website presents data in forms unsuitable for direct display to community
residents:

1. Selecting "Starokostiantyniv REM" returns records from several communities of former districts,
   outdated street names and service objects (poles, transformer substations, roads).
2. GPV is published as continuous text that is updated several times during the evening/night,
   including short clarification lines.

Without a dedicated collection and cleanup mechanism, a service risks showing foreign villages,
non-existent streets or an outdated schedule.

## 3. Goal

Build a **concise, fault-tolerant and free-to-operate** set of three network parsers, one isolated
address directory and derived analytics that turns raw primary-source messages and the official XLSX
into ordered, verified JSON files in an open repository.

## 4. Positioning relative to SvitloSk

- The main practical reference is high-quality data for the **SvitloSk** application.
- The project is **not an internal part** of the application: it is an autonomous social open-data
  mechanism.
- The data format is **own, modern, without backward compatibility** with the old SvitloSk format.

## 5. Project scope

### 5.1. What is IN

1. Parser for **emergency** outages by community addresses (`today`/`tomorrow` slices, change tracking).
2. Parser for **planned** outages by community addresses (pipeline `upcoming → tomorrow → today`).
3. **GPV** parser for 12 subqueues (48 capsules, **no addresses**), two contours "Today"/"Tomorrow",
   dual radar.
4. Verified **community profile** (67 settlements) with cross-verification.
5. Address editorial block (rename dictionary) and exclusion blacklist.
6. Three-tier storage (showcase / 10 days / 30 days) and a static monitoring panel.
7. Autonomous operation via GitHub Actions + external crons, self-healing rollover, watchdog.
8. Isolated "residential address → GPV subqueue" directory (`subqueues`: `tree.json`,
   `registry.json`, `changes.json`) from the official XLSX "Черги на відключення" of the
   Starokostiantyniv REM, for the community's 67 settlements only, with change history.
9. Derived daily/weekly outage analytics (`stats/daily.json`, `stats/weekly.json`) exclusively from
   existing slices and 30-day archives, with no new HTTP requests.

### 5.2. What is deliberately OUT

- **Address-to-subqueue mapping inside `emergency`/`planned`/`gpv` slices** — addresses and GPV
  subqueues remain separate there, as before.
- **Guessing subqueues**: fuzzy search, "looks like", automatic guessing by address proximity.
- **Parsing `.xls`/`.ods` and PDF "Черги на відключення"**: v1 reads `.xlsx` only; PDF and legacy
  formats are not parsed (manual comparison is possible).
- **Own search web UI and public API for residents in v1**: subqueue lookup is a data contract
  (`docs/10` §9) implemented by the consumer application (SvitloSk).
- **Live API verifier `subqueues-verify`** (`hoe.com.ua` endpoints) — v2 backlog, separate research
  and approval.
- Creating/formatting/distributing texts for social media and messengers.
- Visual interface for residents, accounts, push notifications, password-protected web admin.
- Paid infrastructure, cloud databases, browsers (Selenium/Playwright), mandatory AI calls at runtime.

### 5.3. Precise boundaries (ADR-009 decision)

1. **`emergency`/`planned`/`gpv` slices** do not contain and never receive an "address → subqueue"
   mapping; their contracts do not change.
2. **`subqueues`** is a separate isolated directory that reads a **separate** official XLSX
   "Черги на відключення" and writes only `data/subqueues/*`, `data/status/subqueues-*`,
   `data/archive/subqueues/*` and the manifest. An XLSX failure does not affect address slices or GPV.
3. **`stats`** is derived analytics from existing archives; it makes no new HTTP requests and does not
   change parsers.
4. **Address-to-subqueue lookup** is a data contract and a client implementation; there is no own
   UI/API in v1. Primary-source precedence and the disclaimer are mandatory.

## 6. Working principles and quality criteria

1. **Reliability above all:** no address, hour or change is guessed.
2. **Predictability:** same input → same output; rules are transparent and plain-text editable.
3. **Site failure ≠ "no outages":** an error never clears valid files; the state is recorded in status.
4. **Flow separation:** failure of one parser does not stop the others.
5. **Repository cleanliness:** only real data changes are committed; stale logs/archives are pruned
   (10/30 days).

## 7. Stakeholders

| Stakeholder | Interest |
|---|---|
| Community residents | Reliable outage information |
| SvitloSk | A stable machine-readable contract |
| Project owner | Transparency, manageable dictionaries, low cost |
| External services | Free access to JSON via GitHub |

## 8. Success criteria

- Output files contain **no** foreign settlement or technical record.
- The GPV schedule is always valid: 48 capsules, consistent `intervals`.
- A source error does not cause data loss.
- The system runs autonomously; the watchdog alerts on failure.
