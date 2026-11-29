---
name: community-forge
description: >-
  Workflow for building and cross-verifying data/reference/community-profile.json
  for all 67 settlements of Starokostiantyniv urban territorial community using
  KATOTTG, NAIS Registry #26, City Council decisions, OSM settlement boundary
  polygons (without storing geometry), and REM tables.
---

# Community Profile Forge (`tools/profile_builder`)

## Principle: Heavy Forge -> Light Crystal
Runtime parsers must never make external map/API calls. All heavy cross-verification happens offline in `tools/profile_builder`, emitting a compact, validated `data/reference/community-profile.json`.

## Reference Rules
1. **Canonical 67 settlements:** 1 city (`м. Старокостянтинів`, `UA68040390010084208`) + 22 старостинські округи / 66 villages under `UA68040390000011141`. See `docs/03-community-profile.md`.
2. **Spatial verification without geometry retention (ADR-008):**
   - Use exact OSM administrative boundary polygons per settlement (plus a `150–200 m` buffer flagged for manual review only) instead of naive circle radii.
   - Output **only** canonical street type (`вул.`, `пров.`, `просп.`, `пл.`, `б-р`), `name`, `full_name`, `verification` (`official_verified`, `spatial_verified`, `verified_renamed`), `sources`, and `raw_variants`.
   - Never commit OSM polygons, coordinates, or multi-megabyte raw XML/PBF dumps (`26-EX_XML_ATU.xml`, `.osm.pbf`) to git.
3. **Provenance (`SOURCES.md`):** Record dataset name, URL, fetch date, `sha256`, license, and record count for every external input used.
4. **Validation:** Validate generated JSON files against `schemas/community-profile.schema.json`, `schemas/address-rules.schema.json`, and `schemas/exclusions.schema.json` using `FormatChecker`.
