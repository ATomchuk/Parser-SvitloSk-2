"""Contract tests for schemas, terminology sync, config.yaml, and raw fixtures."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent.parent.parent

REQUIRED_SCHEMAS = frozenset(
    {
        "address-rules.schema.json",
        "address-slice.schema.json",
        "community-profile.schema.json",
        "display-outages.schema.json",
        "display-summary.schema.json",
        "exclusions.schema.json",
        "gpv-slice.schema.json",
        "manifest.schema.json",
        "stats-daily.schema.json",
        "stats-monthly.schema.json",
        "stats-ops-weekly.schema.json",
        "stats-weekly.schema.json",
        "status.schema.json",
        "subqueue-changes.schema.json",
        "subqueue-excluded.schema.json",
        "subqueue-registry.schema.json",
        "subqueue-review.schema.json",
        "subqueue-state.schema.json",
        "subqueue-tree.schema.json",
        "unrecognized-addresses.schema.json",
    }
)


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _extract_json_blocks(md_path: Path) -> list[dict[str, Any]]:
    text = md_path.read_text(encoding="utf-8")
    return [
        json.loads(match.group(1))
        for match in re.finditer(r"```json\s*\n(.*?)\n```", text, flags=re.DOTALL)
    ]


def test_all_schemas_valid() -> None:
    schema_files = sorted((ROOT / "schemas").glob("*.schema.json"))
    present_names = {sf.name for sf in schema_files}
    assert REQUIRED_SCHEMAS.issubset(present_names)
    for sf in schema_files:
        Draft202012Validator.check_schema(_load_json(sf))


def test_terminology_valid_and_synced_with_schemas() -> None:
    terms_data = yaml.safe_load((ROOT / "terminology" / "terms.yaml").read_text(encoding="utf-8"))
    terms_schema = _load_json(ROOT / "terminology" / "terms.schema.json")
    Draft202012Validator(terms_schema, format_checker=FormatChecker()).validate(terms_data)

    enum_map = {
        t["id"]: {v["value"] for v in t["values"]}
        for t in terms_data["terms"]
        if t["kind"] == "enum_set"
    }

    addr_schema = _load_json(ROOT / "schemas" / "address-slice.schema.json")
    gpv_schema = _load_json(ROOT / "schemas" / "gpv-slice.schema.json")
    status_schema = _load_json(ROOT / "schemas" / "status.schema.json")
    stats_daily_schema = _load_json(ROOT / "schemas" / "stats-daily.schema.json")
    stats_weekly_schema = _load_json(ROOT / "schemas" / "stats-weekly.schema.json")
    stats_monthly_schema = _load_json(ROOT / "schemas" / "stats-monthly.schema.json")
    sq_registry_schema = _load_json(ROOT / "schemas" / "subqueue-registry.schema.json")
    sq_changes_schema = _load_json(ROOT / "schemas" / "subqueue-changes.schema.json")

    assert enum_map["enum.slice.status"] == set(addr_schema["$defs"]["sliceStatus"]["enum"])
    assert enum_map["enum.event.state"] == set(addr_schema["$defs"]["eventState"]["enum"])
    assert enum_map["enum.address_status"] == set(addr_schema["$defs"]["addressStatus"]["enum"])
    assert enum_map["enum.change_type"] == set(addr_schema["$defs"]["changeType"]["enum"])
    assert enum_map["enum.gpv.status"] == set(gpv_schema["properties"]["status"]["enum"])
    assert enum_map["enum.gpv.mode"] == set(
        gpv_schema["$defs"]["revision"]["properties"]["mode"]["enum"]
    )
    assert enum_map["enum.contour.status"] == set(status_schema["properties"]["status"]["enum"])
    assert enum_map["enum.source_state"] == {
        v for v in status_schema["properties"]["source_state"]["enum"] if v is not None
    }
    assert enum_map["enum.coverage"] == set(stats_daily_schema["$defs"]["coverage"]["enum"])
    assert enum_map["enum.coverage"] == set(stats_weekly_schema["$defs"]["coverage"]["enum"])
    assert enum_map["enum.coverage"] == set(stats_monthly_schema["$defs"]["coverage"]["enum"])
    assert enum_map["enum.street_match"] == set(sq_registry_schema["$defs"]["streetMatch"]["enum"])
    assert enum_map["enum.house_kind"] == set(sq_registry_schema["$defs"]["houseKind"]["enum"])
    assert enum_map["enum.subqueue_change_type"] == set(
        sq_changes_schema["$defs"]["subqueueChangeType"]["enum"]
    )


def test_doc_examples_validate_against_schemas() -> None:
    blocks_07 = _extract_json_blocks(ROOT / "docs" / "07-data-contracts.md")
    expected_07 = [
        "address-slice.schema.json",
        "gpv-slice.schema.json",
        "status.schema.json",
        "manifest.schema.json",
        "unrecognized-addresses.schema.json",
        "stats-daily.schema.json",
        "stats-weekly.schema.json",
        "stats-monthly.schema.json",
        "stats-ops-weekly.schema.json",
        "subqueue-tree.schema.json",
        "subqueue-registry.schema.json",
        "subqueue-changes.schema.json",
        "subqueue-state.schema.json",
        "subqueue-review.schema.json",
        "subqueue-excluded.schema.json",
        "display-outages.schema.json",
        "display-summary.schema.json",
    ]
    assert len(blocks_07) == len(expected_07)
    for block, schema_name in zip(blocks_07, expected_07, strict=True):
        schema = _load_json(ROOT / "schemas" / schema_name)
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(block)

    blocks_03 = _extract_json_blocks(ROOT / "docs" / "03-community-profile.md")
    assert len(blocks_03) == 1
    profile_schema = _load_json(ROOT / "schemas" / "community-profile.schema.json")
    Draft202012Validator(profile_schema, format_checker=FormatChecker()).validate(blocks_03[0])


def test_config_yaml_contains_verified_settings() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    assert cfg["project"]["timezone"] == "Europe/Kyiv"
    assert cfg["community"]["community_id"] == "UA68040390000011141"
    assert cfg["community"]["rem_id"] == 12
    assert cfg["sources"]["type_ids"] == {"emergency": 1, "planned": 2}
    assert cfg["outages"]["overdue_grace_minutes"] == 30
    assert "eventlist" in cfg["selectors"]
    assert "gpv" in cfg["selectors"]
    assert "news" in cfg["selectors"]
    assert "subqueues" in cfg
    assert "subqueues-sync" in cfg["watchdog"]


def test_raw_fixtures_integrity() -> None:
    raw_dir = ROOT / "tests" / "fixtures" / "raw"
    dirs = sorted(p for p in raw_dir.iterdir() if p.is_dir())
    assert len(dirs) == 10
    for d in dirs:
        meta = _load_json(d / "meta.json")
        payloads = list(d.glob("response.*"))
        assert len(payloads) == 1
        raw_bytes = payloads[0].read_bytes()
        assert len(raw_bytes) > 0
        assert hashlib.sha256(raw_bytes).hexdigest() == meta["sha256"]


def test_manifest_schema_accepts_optional_data_contract() -> None:
    schema = _load_json(ROOT / "schemas" / "manifest.schema.json")
    validator = Draft202012Validator(schema, format_checker=FormatChecker())

    base = {
        "schema_version": "1.0",
        "generated_at": "2026-12-19T12:00:00+02:00",
        "datasets": {},
    }
    validator.validate(base)
    validator.validate({**base, "data_contract": {"major": 1, "minor": 0}})

    assert not validator.is_valid({**base, "data_contract": {"major": "1", "minor": 0}})
    assert not validator.is_valid({**base, "data_contract": {"major": 0, "minor": 0}})
    assert not validator.is_valid({**base, "data_contract": {"major": 1, "minor": -1}})
    assert not validator.is_valid(
        {**base, "data_contract": {"major": 1, "minor": 0, "extra": True}}
    )
