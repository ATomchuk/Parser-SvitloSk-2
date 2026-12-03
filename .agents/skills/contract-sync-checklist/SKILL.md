---
name: contract-sync-checklist
description: >-
  Checklist for synchronously updating JSON Schemas (Draft 2020-12),
  terminology/terms.yaml, docs/07-data-contracts.md, docs/14-terminology.md,
  tools/validate_schemas.py, tools/term_lint.py, and tests/unit/test_contracts.py
  whenever adding or modifying data contracts, enums, or pipeline contours.
---

# Contract & Terminology Sync Checklist

## When to Use
- Adding or modifying any `schemas/*.schema.json` file.
- Changing any enum values, dataset names, or adding a new contour in `status.schema.json` or `SHOWCASE_DATASETS`.
- Preparing any PR for Stage 0, `stats`, or `subqueues` contracts.

## Guardrails
1. **Schemas have highest priority:** Every showcase, status, state, or reference JSON must validate against a Draft 2020-12 schema in `schemas/`.
2. **Do not extend restricted enums lightly:** Keep `SourceState` (`http.py`) and `manifest.schema.json` `status` (`ok | waiting | stale | canceled | error`) unchanged unless an explicit ADR approves it. Express coverage via payload fields (`data_available`, `coverage`) and validation failures via `status="error"` + `details`.
3. **Manifest contract requirement:** Every dataset registered in `SHOWCASE_DATASETS` (`src/core/storage.py`) must provide top-level `generated_at` and `status`.

## Checklist
1. **JSON Schema (`schemas/`):** Create or update the Draft 2020-12 schema (`additionalProperties: false` where appropriate, explicit `required`, `format: "date"` / `"date-time"`).
2. **Terminology Registry (`terminology/terms.yaml`):**
   - Add/update terms, fields, datasets, processes, and `enum_set` entries.
   - Mark paths belonging exclusively to the `data` branch with `data_branch: true` (when supported by `terms.schema.json`).
3. **Regenerate Docs (`docs/14-terminology.md`):** Run `.venv\Scripts\python.exe tools/term_render.py --write`.
4. **Update Contract Docs & Validators:**
   - Add matching JSON examples to `docs/07-data-contracts.md`.
   - Register new schema names and example mappings in `tools/validate_schemas.py` and `tests/unit/test_contracts.py` (using required schema name sets rather than hardcoded file counts).
5. **Sync Core Constants & Contours:**
   - Keep `SUBQUEUE_IDS` and `ALL_LIGHT_GRID_48` in `src/core/constants.py` synced with `enum.subqueue_id`.
   - When adding a contour, update `schemas/status.schema.json`, `src/core/status.py`, `src/core/watchdog.py`, `src/core/panel.py`, `config.yaml`, and `src/core/config.py` together.
6. **Changelog & Verification:** Update `CHANGELOG.md` and run all checks via `.venv\Scripts\python.exe`:
   - `tools/validate_schemas.py`
   - `tools/term_lint.py`
   - `tools/term_render.py --check`
   - `tools/check_links.py`
   - `-m pytest tests/unit/test_contracts.py`
