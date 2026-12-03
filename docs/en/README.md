# English documentation (informative translation)

> **Status: informative translation; the Ukrainian version prevails.** This is Stage **B1** (pilot:
> `docs/00`, `docs/01`) of the bilingual layer described in ADR-010 and `docs/19` §6.

The Ukrainian files in [`docs/`](../) are the authoritative source. Files in this directory are
generated from `po/docs/*.po` via `po4a` ([`po4a.cfg`](../../po4a.cfg)) and must not be edited by hand.

## Rules

1. Ukrainian is authoritative; if the English and Ukrainian texts disagree, the Ukrainian wins.
2. Identifiers are never translated: `schema_version`, JSON keys, enum values, statuses, contour names,
   dataset names, `term.id`, file names and paths.
3. Terminology comes from [`terminology/terms.yaml`](../../terminology/terms.yaml) and
   [`terminology/glossary.uk-en.md`](../../terminology/glossary.uk-en.md).
4. Keep headings, order and anchors identical to the Ukrainian source.

## Pilot files

| Ukrainian source | English (derived) |
|---|---|
| [`docs/00-glossary-and-concepts.md`](../00-glossary-and-concepts.md) | [`00-glossary-and-concepts.md`](00-glossary-and-concepts.md) |
| [`docs/01-charter-and-scope.md`](../01-charter-and-scope.md) | [`01-charter-and-scope.md`](01-charter-and-scope.md) |

## Workflow

```bash
po4a-updatepo -f po4a.cfg   # refresh catalogs after Ukrainian changes
po4a po4a.cfg               # rebuild docs/en/*.md
python tools/check_i18n.py  # structural check (no po4a required)
```

Full translation of `docs/02..19` (Stage B2) and public English pages (B3) are a separate initiative
after a stable v1. See [`docs/19`](../19-core-docs-transformation.md) §6.
