# Translation workspace (`po/`)

> Status: **B0–B1 infrastructure** · Ukrainian is authoritative; English is derived.

This directory holds gettext catalogs for the documentation layer:

- `po/docs/*.po` — translations produced from the Ukrainian sources via `po4a-updatepo`.
- `po/docs/*.pot` — generated templates (created by `po4a`).
- `docs/en/*.md` — generated English documents (do **not** edit manually).

`po4a` is a **dev-only** tool (Perl); it is not a runtime dependency and is not installed by `uv`.
Install it locally (`apt install po4a`, `brew install po4a`, or from CPAN) before refreshing catalogs.

Pipeline (see [`po4a.cfg`](../po4a.cfg)):

```bash
po4a-updatepo -f po4a.cfg   # after Ukrainian sources change
po4a po4a.cfg               # rebuild docs/en/*.md
python tools/check_i18n.py  # structural check (runs without po4a)
```

Rules:
- IDs, JSON keys, enum values, statuses, file names and `term.id` are **never** translated.
- Terminology comes from [`terminology/terms.yaml`](../terminology/terms.yaml) and
  [`terminology/glossary.uk-en.md`](../terminology/glossary.uk-en.md).
- If English and Ukrainian disagree, the Ukrainian version prevails (see ADR-010).
