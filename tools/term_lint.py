"""Lint terminology registry consistency against schemas and normative documentation."""

from __future__ import annotations

import ast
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


def _subqueue_ids_from_source() -> list[str]:
    """Read the SUBQUEUE_IDS literal from constants.py without importing the package."""
    path = ROOT / "src" / "core" / "constants.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        targets: list[ast.Name]
        value: ast.expr | None
        if isinstance(node, ast.Assign):
            targets = [target for target in node.targets if isinstance(target, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target]
            value = node.value
        else:
            continue
        if any(target.id == "SUBQUEUE_IDS" for target in targets) and value is not None:
            return [str(item) for item in ast.literal_eval(value)]
    return []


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
    stats_daily_schema = load_json(ROOT / "schemas" / "stats-daily.schema.json")
    stats_weekly_schema = load_json(ROOT / "schemas" / "stats-weekly.schema.json")
    stats_monthly_schema = load_json(ROOT / "schemas" / "stats-monthly.schema.json")
    subqueue_registry_schema = load_json(ROOT / "schemas" / "subqueue-registry.schema.json")
    subqueue_changes_schema = load_json(ROOT / "schemas" / "subqueue-changes.schema.json")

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
        ("enum.coverage", set(stats_daily_schema["$defs"]["coverage"]["enum"])),
        ("enum.street_match", set(subqueue_registry_schema["$defs"]["streetMatch"]["enum"])),
        ("enum.house_kind", set(subqueue_registry_schema["$defs"]["houseKind"]["enum"])),
        (
            "enum.subqueue_change_type",
            set(subqueue_changes_schema["$defs"]["subqueueChangeType"]["enum"]),
        ),
    ]
    if set(stats_weekly_schema["$defs"]["coverage"]["enum"]) != set(
        stats_daily_schema["$defs"]["coverage"]["enum"]
    ):
        errors.append("Coverage enum mismatch between stats-daily and stats-weekly schemas")
    if set(stats_monthly_schema["$defs"]["coverage"]["enum"]) != set(
        stats_daily_schema["$defs"]["coverage"]["enum"]
    ):
        errors.append("Coverage enum mismatch between stats-daily and stats-monthly schemas")
    for enum_id, schema_vals in schema_checks:
        if enum_id not in enum_map:
            errors.append(f"Missing {enum_id} in terminology/terms.yaml")
        elif enum_map[enum_id] != schema_vals:
            errors.append(
                f"Enum mismatch for {enum_id}: "
                f"terms={sorted(enum_map[enum_id])} vs schema={sorted(schema_vals)}"
            )

    # W2: code_refs exist for canonical terms (proposed terms may point to planned code).
    for term in terms:
        if term.get("status") != "canonical":
            continue
        for code_ref in term.get("code_refs") or []:
            if not (ROOT / str(code_ref).rstrip("/")).exists():
                errors.append(f"{term['id']}: code_ref missing: {code_ref}")

    # W2: data_paths either exist in this branch or are explicitly marked data_branch.
    for term in terms:
        if term.get("data_branch") is True:
            continue
        for data_path in term.get("data_paths") or []:
            if not (ROOT / str(data_path).rstrip("/")).exists():
                errors.append(f"{term['id']}: data_path missing: {data_path}")

    # W2: code SUBQUEUE_IDS == enum.subqueue_id.
    source_subqueues = _subqueue_ids_from_source()
    registry_subqueues = enum_map.get("enum.subqueue_id")
    if not source_subqueues:
        errors.append("Could not read SUBQUEUE_IDS from src/core/constants.py")
    elif registry_subqueues is None:
        errors.append("Missing enum.subqueue_id in terminology/terms.yaml")
    elif sorted(source_subqueues) != sorted(registry_subqueues):
        errors.append(
            f"SUBQUEUE_IDS mismatch: code={sorted(source_subqueues)} "
            f"vs terms={sorted(registry_subqueues)}"
        )

    # W2: status="..." literals in src/ must belong to a status enum set.
    allowed_status_values: set[str] = set()
    for status_enum_id in ("enum.contour.status", "enum.slice.status", "enum.gpv.status"):
        allowed_status_values |= enum_map.get(status_enum_id, set())
    status_literal_re = re.compile(r"(?<![A-Za-z_])status\s*=\s*[\"']([a-z_]+)[\"']")
    for py_path in sorted((ROOT / "src").rglob("*.py")):
        text = py_path.read_text(encoding="utf-8")
        for line_number, line in enumerate(text.splitlines(), 1):
            for match in status_literal_re.finditer(line):
                value = match.group(1)
                if value not in allowed_status_values:
                    errors.append(
                        f"status literal {value!r} is not in a status enum "
                        f"({py_path.relative_to(ROOT)}:{line_number})"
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
        f"{len(schema_checks)}/{len(schema_checks)} enum sets synced, "
        f"SUBQUEUE_IDS synced, 0 deprecated usages)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
