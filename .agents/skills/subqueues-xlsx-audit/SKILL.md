---
name: subqueues-xlsx-audit
description: >-
  Offline audit runbook for the official hoe.com.ua REM-12 "Черги на відключення"
  XLSX file in tmp/subqueues_audit/, calibrating guards, verifying 67 settlements,
  checking the 4 ambiguous homonym villages, and validating --accept-mass-change.
---

# `subqueues` Offline XLSX Audit Runbook

## When to Use
- Before releasing changes to `src/core/subqueues/` or `data/reference/subqueues_rules/`.
- Whenever `subqueues-sync` reports `layout_changed` or `guard_failed` (`exit 2`).
- Before approving a mass queue reform with `--accept-mass-change`.

## Guardrails
1. **Never commit raw XLSX to git:** `docProps/core.xml` contains employee personal data (`<cp:lastModifiedBy>`), and the file belongs to `hoe.com.ua`. Keep raw files only in `tmp/subqueues_audit/` (gitignored); commit only synthetic `.xlsx` fixtures in `tests/golden/`.
2. **Never bypass WAF / HTTP 403:** If a polite GET returns HTTP 403 or an anti-bot challenge, stop immediately and ask the owner to download the XLSX manually into `tmp/subqueues_audit/`.
3. **Pure `zipfile + lxml.etree` only:** Never rely on `openpyxl`. Enforce zip-bomb and XXE limits (compressed `<= 8 MB`, uncompressed `<= 40 MB`, ZIP entries `<= 500`, `resolve_entities=False`, `no_network=True`), require cell `r` attributes (sparse cells), handle numeric `<v>` cells without `t="s"`, and check column D format (`'<X.Y>. підчерга'`).

## Procedure
1. **Container & Header Check:** Inspect `sha256`, file size, ZIP entry count, target sheet (`Аркуш1`), header row (`Населений пункт | Вулиця | Список будинків | Черга/підчерга`), and ensure zero empty data cells or missing `r` coordinates.
2. **67-Settlement Coverage & Homonyms:** Verify `67 / 67` community settlements match (`100 %`) and audit the 4 confirmed `ambiguous_in_rem` villages (`с. Залісся`, `с. Писарівка`, `с. Решнівка`, `с. Дубина`) so unknown neighbor streets stay in `subqueues-review.json`.
3. **Street Prefixes & House Tokens:**
   - Remember: Starokostiantyniv community has no boulevards (`бул.*` is an editorial typo for `вул.`).
   - Verify residential token classes (`house`, `house_frac`, `block`, `entrance`, `apartment`) vs `excluded` (`garage`, `box`, `premises`, `pole`, `road_km`, non-residential parentheticals) vs `review` (ranges, ambiguous marks).
4. **Approving Mass Changes:** If `guard_failed` triggers, confirm the cause is a genuine REM-12 queue reform (not a truncated sheet or shifted columns) before running with `--accept-mass-change`.
