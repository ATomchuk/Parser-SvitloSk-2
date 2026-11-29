"""Validate JSON Schemas, terminology registry, doc JSON examples, and config.yaml."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_CONFIG_KEYS = (
    "project",
    "community",
    "http",
    "sources",
    "selectors",
    "outages",
    "retention",
    "watchdog",
)


def extract_json_blocks(md_path: Path) -> list[dict[str, Any]]:
    """Extract fenced ```json code blocks from a Markdown file."""
    text = md_path.read_text(encoding="utf-8")
    blocks: list[dict[str, Any]] = []
    for match in re.finditer(r"```json\s*\n(.*?)\n```", text, flags=re.DOTALL):
        loaded = json.loads(match.group(1))
        if not isinstance(loaded, dict):
            raise ValueError(f"Expected JSON object in {md_path}")
        blocks.append(loaded)
    return blocks


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return data


def main() -> int:
    schema_files = sorted((ROOT / "schemas").glob("*.schema.json"))
    if not schema_files:
        print("ERROR: No schema files found in schemas/", file=sys.stderr)
        return 1

    schemas: dict[str, dict[str, Any]] = {}
    for sf in schema_files:
        schema_obj = load_json(sf)
        Draft202012Validator.check_schema(schema_obj)
        schemas[sf.name] = schema_obj
    print(f"OK: {len(schemas)} JSON Schemas valid (Draft 2020-12)")

    # Terminology registry
    terms_data = yaml.safe_load((ROOT / "terminology" / "terms.yaml").read_text(encoding="utf-8"))
    terms_schema = load_json(ROOT / "terminology" / "terms.schema.json")
    Draft202012Validator.check_schema(terms_schema)
    Draft202012Validator(terms_schema, format_checker=FormatChecker()).validate(terms_data)
    print("OK: terminology/terms.yaml matches terms.schema.json")

    # Docs JSON examples
    docs07_blocks = extract_json_blocks(ROOT / "docs" / "07-data-contracts.md")
    expected_07 = [
        "address-slice.schema.json",
        "gpv-slice.schema.json",
        "status.schema.json",
        "manifest.schema.json",
        "unrecognized-addresses.schema.json",
    ]
    if len(docs07_blocks) != len(expected_07):
        print(
            f"ERROR: Expected {len(expected_07)} JSON examples in docs/07, "
            f"got {len(docs07_blocks)}",
            file=sys.stderr,
        )
        return 1
    for idx, (block, schema_name) in enumerate(
        zip(docs07_blocks, expected_07, strict=True), start=1
    ):
        Draft202012Validator(schemas[schema_name], format_checker=FormatChecker()).validate(block)
        print(f"OK: docs/07 example #{idx} valid against {schema_name}")

    docs03_blocks = extract_json_blocks(ROOT / "docs" / "03-community-profile.md")
    if len(docs03_blocks) != 1:
        print(
            f"ERROR: Expected 1 JSON example in docs/03, got {len(docs03_blocks)}",
            file=sys.stderr,
        )
        return 1
    Draft202012Validator(
        schemas["community-profile.schema.json"], format_checker=FormatChecker()
    ).validate(docs03_blocks[0])
    print("OK: docs/03 example valid against community-profile.schema.json")

    # config.yaml top-level sanity check
    config_obj = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    if not isinstance(config_obj, dict):
        print("ERROR: config.yaml must load as a mapping", file=sys.stderr)
        return 1
    missing = [k for k in REQUIRED_CONFIG_KEYS if k not in config_obj]
    if missing:
        print(f"ERROR: config.yaml missing required keys: {missing}", file=sys.stderr)
        return 1
    print(f"OK: config.yaml valid ({len(config_obj)} top-level sections)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
