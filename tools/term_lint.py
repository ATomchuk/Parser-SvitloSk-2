"""Lint terminology registry consistency against schemas and normative documentation."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent

SKIP_DOC_FILES = {
    "14-terminology.md",
    "15-readiness-assessment.md",
}


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def main() -> int:
    errors: list[str] = []

    terms_data = yaml.safe_load((ROOT / "terminology" / "terms.yaml").read_text(encoding="utf-8"))
    terms_schema = load_json(ROOT / "terminology" / "terms.schema.json")
    Draft202012Validator(terms_schema, format_checker=FormatChecker()).validate(terms_data)

    terms: list[dict[str, Any]] = terms_data["terms"]
    seen_ids: set[str] = set()
    by_id: dict[str, dict[str, Any]] = {}
    for term in terms:
        tid = str(term["id"])
        if tid in seen_ids:
            errors.append(f"Duplicate term id: {tid}")
        seen_ids.add(tid)
        by_id[tid] = term

    # Check deprecated entries have valid replaced_by
    deprecated_tokens: list[str] = []
    for term in terms:
        if term.get("status") == "deprecated":
            rep = term.get("replaced_by")
            if not rep or rep not in by_id:
                errors.append(
                    f"Deprecated term {term['id']} has missing/unknown replaced_by={rep!r}"
                )
            short_name = str(term["id"]).split(".", 1)[-1]
            deprecated_tokens.append(short_name)

    # Check enum_set entries match schemas/*.schema.json
    enum_map: dict[str, set[str]] = {
        str(t["id"]): {str(v["value"]) for v in t["values"]}
        for t in terms
        if t["kind"] == "enum_set"
    }

    addr_schema = load_json(ROOT / "schemas" / "address-slice.schema.json")
    gpv_schema = load_json(ROOT / "schemas" / "gpv-slice.schema.json")
    status_schema = load_json(ROOT / "schemas" / "status.schema.json")

    schema_checks: list[tuple[str, set[str]]] = [
        ("enum.slice.status", set(addr_schema["$defs"]["sliceStatus"]["enum"])),
        ("enum.event.state", set(addr_schema["$defs"]["eventState"]["enum"])),
        ("enum.address_status", set(addr_schema["$defs"]["addressStatus"]["enum"])),
        ("enum.change_type", set(addr_schema["$defs"]["changeType"]["enum"])),
        ("enum.gpv.status", set(gpv_schema["properties"]["status"]["enum"])),
        ("enum.gpv.mode", set(gpv_schema["$defs"]["revision"]["properties"]["mode"]["enum"])),
        ("enum.contour.status", set(status_schema["properties"]["status"]["enum"])),
        (
            "enum.source_state",
            {str(v) for v in status_schema["properties"]["source_state"]["enum"] if v is not None},
        ),
    ]
    for enum_id, schema_vals in schema_checks:
        if enum_id not in enum_map:
            errors.append(f"Missing {enum_id} in terminology/terms.yaml")
        elif enum_map[enum_id] != schema_vals:
            errors.append(
                f"Enum mismatch for {enum_id}: "
                f"terms={sorted(enum_map[enum_id])} vs schema={sorted(schema_vals)}"
            )

    # Scan docs/00..docs/13 for deprecated term usages
    for md_path in sorted((ROOT / "docs").glob("*.md")):
        if md_path.name in SKIP_DOC_FILES:
            continue
        text = md_path.read_text(encoding="utf-8")
        for token in deprecated_tokens:
            if re.search(rf"\b{re.escape(token)}\b", text):
                errors.append(
                    f"Deprecated identifier {token!r} used in {md_path.relative_to(ROOT)}"
                )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    print(
        f"OK: term_lint passed ({len(terms)} unique terms, "
        f"{len(schema_checks)}/{len(schema_checks)} enum sets synced, 0 deprecated usages)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
